package proctree_test

import (
	"bytes"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// The fixture binary every test in this file spawns. It is built once per test
// binary run from `./treefixture` (see treefixture/main.go for the three signal
// behaviours it offers) and removed afterwards.
var fixturePath string

// fixtureExeName is the file name the OS-level residue checks match on. It is the
// name of the fixture binary, not a random temp name, because the Windows check
// reads it from a process snapshot.
const fixtureExeName = "treefixture"

// fixturePathEnv names an already built fixture binary. It exists so the suite can
// run on a machine without a Go toolchain — the Windows real-machine check
// cross-compiles both binaries from WSL and then runs them there — and so that
// binary keeps the name the Windows residue check matches on.
const fixturePathEnv = "PROCTREE_FIXTURE"

func TestMain(m *testing.M) {
	if prebuilt := os.Getenv(fixturePathEnv); prebuilt != "" {
		fixturePath = prebuilt
		if _, err := os.Stat(fixturePath); err != nil {
			fmt.Fprintf(os.Stderr, "proctree_test: %s=%q: %v\n", fixturePathEnv, prebuilt, err)
			os.Exit(1)
		}
		os.Exit(m.Run())
	}
	dir, err := os.MkdirTemp("", "proctree-fixture-")
	if err != nil {
		fmt.Fprintf(os.Stderr, "proctree_test: fixture dir: %v\n", err)
		os.Exit(1)
	}
	fixturePath = filepath.Join(dir, fixtureExeName+exeSuffix())
	build := exec.Command(goTool(), "build", "-o", fixturePath, "./treefixture")
	var out bytes.Buffer
	build.Stdout = &out
	build.Stderr = &out
	if err := build.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "proctree_test: build fixture: %v\n%s\n", err, out.String())
		os.RemoveAll(dir)
		os.Exit(1)
	}
	code := m.Run()
	os.RemoveAll(dir)
	os.Exit(code)
}

// goTool finds the go command that is running this test binary.
func goTool() string {
	if path, err := exec.LookPath("go"); err == nil {
		return path
	}
	return filepath.Join(runtime.GOROOT(), "bin", "go")
}

func exeSuffix() string {
	if runtime.GOOS == "windows" {
		return ".exe"
	}
	return ""
}

// fixtureOptions is one fixture tree to start.
type fixtureOptions struct {
	// depth is the number of generations: 3 means root -> child -> grandchild.
	depth int
	// ignoreLeaf makes the deepest process ignore termination requests, which is
	// what a worker's grandchild does when it has its own handler.
	ignoreLeaf bool
	// ignoreSignals makes every generation ignore termination requests, so a test
	// can keep the cooperative request out of the picture.
	ignoreSignals bool
	// selfExit makes every generation leave on its own after this long, without
	// any signal.
	selfExit time.Duration
}

// fixture is one started tree, addressed generation by generation.
type fixture struct {
	// pids maps depth to process id: 3 is the root, 1 the grandchild.
	pids map[int]int
	// dir holds the pid files, so a test can re-read them at any time.
	dir string
}

// command builds the fixture command for opts, without starting it.
func command(t *testing.T, dir string, opts fixtureOptions) *exec.Cmd {
	t.Helper()
	args := []string{"-pids", dir, "-depth", strconv.Itoa(opts.depth)}
	if opts.ignoreLeaf {
		args = append(args, "-ignore-leaf")
	}
	if opts.ignoreSignals {
		args = append(args, "-ignore-signals")
	}
	if opts.selfExit > 0 {
		args = append(args, "-self-exit", opts.selfExit.String())
	}
	return exec.Command(fixturePath, args...)
}

// startUnsupervised starts the same fixture with plain os/exec. No containment,
// which is exactly what the desktop host had before this package existed.
func startUnsupervised(t *testing.T, opts fixtureOptions) (*exec.Cmd, fixture) {
	t.Helper()
	dir := t.TempDir()
	cmd := command(t, dir, opts)
	if err := cmd.Start(); err != nil {
		t.Fatalf("start fixture: %v", err)
	}
	t.Cleanup(func() {
		_ = cmd.Process.Kill()
		_, _ = cmd.Process.Wait()
	})
	return cmd, fixture{dir: dir, pids: readEveryGeneration(t, dir, opts.depth)}
}

// startSupervised starts the fixture through proctree and waits until every
// generation is running.
func startSupervised(t *testing.T, opts fixtureOptions) (*proctree.Tree, fixture) {
	t.Helper()
	dir := t.TempDir()
	tree, err := proctree.Start(command(t, dir, opts))
	if err != nil {
		t.Fatalf("proctree.Start: %v", err)
	}
	t.Cleanup(func() {
		// A failed assertion must not leave the tree running on the machine.
		_, _ = tree.Kill(0)
		_ = tree.Close()
	})
	return tree, fixture{dir: dir, pids: readEveryGeneration(t, dir, opts.depth)}
}

// readEveryGeneration waits for the pid file of every generation and returns them
// by depth. It also insists the numbers are distinct and alive: a fixture whose
// middle process died early would make a "the tree is gone" assertion pass for
// the wrong reason.
func readEveryGeneration(t *testing.T, dir string, depth int) map[int]int {
	t.Helper()
	pids := make(map[int]int, depth)
	deadline := time.Now().Add(20 * time.Second)
	for level := depth; level >= 1; level-- {
		path := filepath.Join(dir, fmt.Sprintf("pid-%d", level))
		var raw []byte
		for {
			data, err := os.ReadFile(path)
			if err == nil && len(data) > 0 {
				raw = data
				break
			}
			if time.Now().After(deadline) {
				t.Fatalf("generation %d never wrote %s", level, path)
			}
			time.Sleep(5 * time.Millisecond)
		}
		pid, err := strconv.Atoi(strings.TrimSpace(string(raw)))
		if err != nil {
			t.Fatalf("generation %d wrote %q: %v", level, raw, err)
		}
		if !processAlive(pid) {
			t.Fatalf("generation %d (pid %d) is not running after it reported itself", level, pid)
		}
		pids[level] = pid
	}
	seen := make(map[int]int, len(pids))
	for level, pid := range pids {
		if other, ok := seen[pid]; ok {
			t.Fatalf("generations %d and %d share pid %d", other, level, pid)
		}
		seen[pid] = level
	}
	return pids
}

// TestKillingOnlyTheParentLeavesTheGrandchild is the reason this package exists,
// and it must keep showing the leak: with plain os/exec, killing the root leaves
// the middle process and the grandchild running, because nothing on either
// platform terminates descendants of a process that dies.
//
// It is the executable form of `docs/MYGO_HOST_CONTRACT.md` §3.1 A9. If this test
// ever fails, the platform started collecting orphans by itself and the
// containment in proc_windows.go / proc_unix.go can be reconsidered.
func TestKillingOnlyTheParentLeavesTheGrandchild(t *testing.T) {
	cmd, tree := startUnsupervised(t, fixtureOptions{depth: 3})
	root, middle, grandchild := tree.pids[3], tree.pids[2], tree.pids[1]

	if err := cmd.Process.Kill(); err != nil {
		t.Fatalf("kill root: %v", err)
	}
	_, _ = cmd.Process.Wait()
	waitUntil(t, "root to be gone", func() bool { return !processAlive(root) })

	// The other two are not the root's children any more, so no wait can find
	// them: the leak is invisible to the API that started the tree.
	for _, survivor := range []int{middle, grandchild} {
		if !processAlive(survivor) {
			t.Fatalf("pid %d died with the root; this test documents a leak that no longer exists", survivor)
		}
	}
	t.Logf("uncontained tree: root %d killed, middle %d and grandchild %d still running", root, middle, grandchild)

	// Clean up the survivors directly: nothing else on the machine will.
	killDirectly(t, grandchild)
	killDirectly(t, middle)
	waitUntil(t, "the uncontained survivors to be gone", func() bool {
		return !processAlive(middle) && !processAlive(grandchild)
	})
}

// TestKillTerminatesEveryGeneration is A9 itself: the grandchild ignores the
// cooperative request, so the tree cannot leave on its own and Kill must escalate
// to the platform's hard kill — and report that it did.
func TestKillTerminatesEveryGeneration(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3, ignoreLeaf: true})
	pids := fixture.pids

	if got := tree.PID(); got != pids[3] {
		t.Fatalf("Tree.PID() = %d, want the root %d", got, pids[3])
	}

	// The machine's own view of the tree before the kill — what `Get-Process` shows
	// in the Windows acceptance check, read here from the process table.
	if before := liveFixturePids(t); len(before) < 3 {
		t.Fatalf("the process table holds %v before Kill, want every generation", before)
	} else {
		t.Logf("process table before Kill: %v", before)
	}

	escalated, err := tree.Kill(2 * time.Second)
	if err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if !escalated {
		t.Fatal("Kill reported no escalation, but the grandchild ignores the cooperative request")
	}
	for level := 3; level >= 1; level-- {
		if processAlive(pids[level]) {
			t.Fatalf("generation %d (pid %d) is still running after Kill", level, pids[level])
		}
	}
	left, err := tree.Snapshot()
	if err != nil {
		t.Fatalf("Snapshot after Kill: %v", err)
	}
	if len(left) != 0 {
		t.Fatalf("Snapshot after Kill still lists %v", left)
	}
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("process table still holds fixture processes %v after Kill", residue)
	}
}

// TestTreeKeepsDescendantsAfterTheRootExits is the state the desktop actually ends
// up in after a crash: the root is gone and nothing has cleaned up yet, so the
// survivors are in the tree but are nobody's children. The tree must still name
// them and still be able to kill them.
func TestTreeKeepsDescendantsAfterTheRootExits(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3, ignoreLeaf: true})
	root, middle, grandchild := fixture.pids[3], fixture.pids[2], fixture.pids[1]

	// A crash, not a termination: the root dies alone.
	killDirectly(t, root)
	waitUntil(t, "the root to die", func() bool { return !processAlive(root) })
	if !processAlive(middle) || !processAlive(grandchild) {
		t.Fatal("the descendants died with the root; this test needs them to outlive it")
	}

	left, err := tree.Snapshot()
	if err != nil && err != proctree.ErrSnapshotUnsupported {
		t.Fatalf("Snapshot after the root died: %v", err)
	}
	listed := make(map[int]bool, len(left))
	for _, process := range left {
		listed[process.PID] = true
	}
	if err == nil {
		if listed[root] {
			t.Fatalf("Snapshot still lists the dead root %d: %v", root, left)
		}
		for _, survivor := range []int{middle, grandchild} {
			if !listed[survivor] {
				t.Fatalf("Snapshot does not list survivor %d: %v", survivor, left)
			}
		}
	}

	escalated, err := tree.Kill(2 * time.Second)
	if err != nil {
		t.Fatalf("Kill after the root died: %v", err)
	}
	if !escalated {
		t.Fatal("Kill reported no escalation although the grandchild ignores the cooperative request")
	}
	for _, pid := range []int{middle, grandchild} {
		if processAlive(pid) {
			t.Fatalf("survivor %d is still running after Kill", pid)
		}
	}
	if residue := liveFixturePids(t); len(residue) != 0 {
		t.Fatalf("process table still holds fixture processes %v after Kill", residue)
	}
}

// TestKillEndsInTheGraceWindowWithoutEscalation pins the other half of Kill: a
// tree that leaves on its own during the grace window is not hard-killed, and
// Kill says so.
func TestKillEndsInTheGraceWindowWithoutEscalation(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3, ignoreSignals: true, selfExit: 1500 * time.Millisecond})

	// Without a tree that is still there, "no escalation" would only mean "nothing
	// to kill", and the grace window would never be exercised.
	if left, err := tree.Snapshot(); err == nil && len(left) == 0 {
		t.Fatal("the tree had already left before Kill; the grace window would not be tested")
	} else if err != nil && err != proctree.ErrSnapshotUnsupported {
		t.Fatalf("Snapshot: %v", err)
	}

	started := time.Now()
	escalated, err := tree.Kill(15 * time.Second)
	if err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if escalated {
		t.Fatal("Kill escalated although the tree left inside the grace window")
	}
	// The fixture ignores the cooperative request, so the only way this returned
	// without escalating is the grace window: Kill waited for the tree instead of
	// killing it at once.
	if waited := time.Since(started); waited < 500*time.Millisecond {
		t.Fatalf("Kill returned after %s without escalating; it did not wait out a grace window", waited)
	}
	for level, pid := range fixture.pids {
		if processAlive(pid) {
			t.Fatalf("generation %d (pid %d) is still running", level, pid)
		}
	}
}

// TestKillWithZeroGraceSkipsTheCooperativePhase pins grace <= 0: no waiting, the
// tree is terminated immediately, and the result says it escalated.
func TestKillWithZeroGraceSkipsTheCooperativePhase(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3})

	start := time.Now()
	escalated, err := tree.Kill(0)
	if err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if !escalated {
		t.Fatal("Kill(0) reported no escalation; it must not wait for a grace window")
	}
	if elapsed := time.Since(start); elapsed > 5*time.Second {
		t.Fatalf("Kill(0) took %s; it must not wait out a grace window", elapsed)
	}
	for level, pid := range fixture.pids {
		if processAlive(pid) {
			t.Fatalf("generation %d (pid %d) is still running after Kill(0)", level, pid)
		}
	}
}

// TestSnapshotListsEveryGeneration checks the descendant probe against the pids
// the fixture reports itself, so a tree of three is seen as three.
func TestSnapshotListsEveryGeneration(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3})

	got, err := tree.Snapshot()
	if err != nil {
		if err == proctree.ErrSnapshotUnsupported {
			t.Skipf("no descendant enumeration on %s: %v", runtime.GOOS, err)
		}
		t.Fatalf("Snapshot: %v", err)
	}
	listed := make(map[int]bool, len(got))
	for _, process := range got {
		listed[process.PID] = true
	}
	for level, pid := range fixture.pids {
		if !listed[pid] {
			t.Fatalf("Snapshot does not list generation %d (pid %d): %v", level, pid, got)
		}
	}
	if len(listed) != len(fixture.pids) {
		t.Fatalf("Snapshot lists %v, want exactly the three fixture pids %v", got, fixture.pids)
	}
}

// TestCloseIsIdempotentAndLeavesNoLiveProcess pins the release path: after Kill,
// Close can be called twice, and nothing from the tree is left running.
func TestCloseIsIdempotentAndLeavesNoLiveProcess(t *testing.T) {
	tree, fixture := startSupervised(t, fixtureOptions{depth: 3, ignoreLeaf: true})
	if _, err := tree.Kill(time.Second); err != nil {
		t.Fatalf("Kill: %v", err)
	}
	if err := tree.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if err := tree.Close(); err != nil {
		t.Fatalf("second Close: %v", err)
	}
	if _, err := tree.Snapshot(); err == nil {
		t.Fatal("Snapshot on a closed tree returned no error")
	}
	for level, pid := range fixture.pids {
		if processAlive(pid) {
			t.Fatalf("generation %d (pid %d) is still running after Close", level, pid)
		}
	}
}

// TestExitWindowExceedsTheWorkerBudget is A8 as a test: the host's exit window
// must stay strictly longer than the worker's convergence budget, and both must
// keep the numbers the contract records.
func TestExitWindowExceedsTheWorkerBudget(t *testing.T) {
	if proctree.WorkerConvergeBudget != 8*time.Second {
		t.Fatalf("WorkerConvergeBudget = %s, contract A8 records 8s", proctree.WorkerConvergeBudget)
	}
	if proctree.HostExitWindow != 10*time.Second {
		t.Fatalf("HostExitWindow = %s, contract A8 records 10s", proctree.HostExitWindow)
	}
	if proctree.HostExitWindow <= proctree.WorkerConvergeBudget {
		t.Fatalf("HostExitWindow %s must be strictly longer than WorkerConvergeBudget %s",
			proctree.HostExitWindow, proctree.WorkerConvergeBudget)
	}
}

// waitUntil polls condition until it holds or a test-length deadline passes.
func waitUntil(t *testing.T, what string, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(20 * time.Second)
	for {
		if condition() {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("timed out waiting for %s", what)
		}
		time.Sleep(10 * time.Millisecond)
	}
}
