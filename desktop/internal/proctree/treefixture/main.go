// Command treefixture is the process tree the proctree tests need and no test
// binary can provide by itself: a real three-generation tree of processes that
// each outlive the shell code that started them.
//
//	treefixture -pids DIR -depth 3 [-ignore-leaf] [-ignore-signals] [-self-exit 300ms]
//
// Every generation writes its own pid to DIR/pid-<depth>, so a test can address
// a generation it never started (the grandchild belongs to the middle process,
// not to the test). Depth 3 or more means: this process starts one child with
// depth-1 using its own executable, and waits for it.
//
// The three signal behaviours are what makes "terminate the tree" testable:
//
//   - default: the first termination request (SIGTERM / SIGINT / CTRL_BREAK)
//     makes the process exit 0, the cooperative shape a worker is expected to have.
//   - -ignore-leaf: the depth-1 process ignores termination requests instead.
//     A parent-only kill therefore leaves a survivor, which is the leak A9 is
//     about.
//   - -ignore-signals: every generation ignores termination requests, so a test
//     can keep the cooperative request out of the picture and measure the grace
//     window itself.
//   - -self-exit: every generation exits 0 after the duration without any
//     signal, which lets a test show the grace window ending in no escalation.
//
// It is a test fixture, not a product binary: nothing outside
// `desktop/internal/proctree` builds or ships it.
package main

import (
	"flag"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"
)

func main() {
	pids := flag.String("pids", "", "directory to write pid-<depth> files into (required)")
	depth := flag.Int("depth", 3, "number of generations to create, counting this one")
	ignoreLeaf := flag.Bool("ignore-leaf", false, "the depth-1 process ignores termination requests")
	ignoreSignals := flag.Bool("ignore-signals", false, "every generation ignores termination requests")
	selfExit := flag.Duration("self-exit", 0, "every generation exits after this duration without a signal")
	flag.Parse()

	if *pids == "" || *depth < 1 {
		fmt.Fprintln(os.Stderr, "treefixture: -pids is required and -depth must be >= 1")
		os.Exit(2)
	}

	// The pid file is written before any child exists: a test that reads all
	// three can then assume the grandchild, not just the shape of the tree.
	if err := writePID(*pids, *depth); err != nil {
		fmt.Fprintf(os.Stderr, "treefixture: %v\n", err)
		os.Exit(1)
	}

	requested := make(chan os.Signal, 4)
	// Notifying is what makes the request reachable on both platforms: on
	// Windows the console control event is delivered to os.Interrupt handlers,
	// and without a handler the runtime exits 2 on its own, which would make the
	// leaf indistinguishable from a cooperative one.
	signal.Notify(requested, os.Interrupt, syscall.SIGTERM)

	ignores := *ignoreSignals || (*ignoreLeaf && *depth == 1)
	go func() {
		for range requested {
			if ignores {
				continue
			}
			os.Exit(0)
		}
	}()

	if *selfExit > 0 {
		time.AfterFunc(*selfExit, func() { os.Exit(0) })
	}

	if *depth == 1 {
		select {}
	}

	self, err := os.Executable()
	if err != nil {
		fmt.Fprintf(os.Stderr, "treefixture: resolve own executable: %v\n", err)
		os.Exit(1)
	}
	args := []string{"-pids", *pids, "-depth", fmt.Sprint(*depth - 1)}
	if *ignoreLeaf {
		args = append(args, "-ignore-leaf")
	}
	if *ignoreSignals {
		args = append(args, "-ignore-signals")
	}
	if *selfExit > 0 {
		args = append(args, "-self-exit", selfExit.String())
	}
	child := exec.Command(self, args...)
	// No new process group and no CREATE_NEW_PROCESS_GROUP: grandchildren must
	// stay inside whatever containment the parent was given, which is exactly
	// what the test of a process-group kill depends on.
	child.Stdout = os.Stdout
	child.Stderr = os.Stderr
	if err := child.Start(); err != nil {
		fmt.Fprintf(os.Stderr, "treefixture: start child: %v\n", err)
		os.Exit(1)
	}
	if err := child.Wait(); err != nil {
		if exit, ok := err.(*exec.ExitError); ok {
			os.Exit(exit.ExitCode())
		}
		os.Exit(1)
	}
}

// writePID writes depth's pid where a test expects it. The file is written to a
// temporary name and renamed, so a test that polls for it never reads a
// half-written number.
func writePID(dir string, depth int) error {
	final := filepath.Join(dir, fmt.Sprintf("pid-%d", depth))
	tmp := final + ".tmp"
	if err := os.WriteFile(tmp, []byte(fmt.Sprint(os.Getpid())), 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, final)
}
