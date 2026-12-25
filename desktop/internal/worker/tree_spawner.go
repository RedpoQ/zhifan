package worker

import (
	"fmt"
	"os/exec"

	"github.com/RedpoQ/zhifan/desktop/internal/proctree"
)

// TreeSpawner starts the worker inside a process tree the host owns (A9).
//
// It is `ExecSpawner` plus containment: the same pipes, the same environment
// rule, the same one Wait and one Kill the session already holds — only the
// owner of the child changes. The tree is created before the process is resumed,
// so there is no window in which a worker runs unmanaged, and a platform that
// cannot contain it refuses the start instead of running an unmanaged backend.
type TreeSpawner struct{}

// Spawn starts one worker under a platform process tree.
//
// The tree owns `cmd.Wait`; this method must not call it, and neither must a
// caller of the resulting [Process] — `Process.Wait` forwards to the tree, which
// also reaps the descendants the worker left behind.
func (TreeSpawner) Spawn(spec Spec) (*Process, error) {
	if spec.Python == "" || spec.Backend == "" {
		return nil, fmt.Errorf("worker: python and backend directory are required")
	}
	cmd := exec.Command(spec.Python, "-u", "-m", workerModule)
	cmd.Dir = spec.Backend
	cmd.Env = spec.Environment()
	configureWindowlessChild(cmd)
	if spec.Stderr != nil {
		cmd.Stderr = spec.Stderr
	}
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return nil, fmt.Errorf("worker: stdin pipe: %w", err)
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		_ = stdin.Close()
		return nil, fmt.Errorf("worker: stdout pipe: %w", err)
	}

	tree, err := proctree.Start(cmd)
	if err != nil {
		// A9: no containment means no backend. Nothing was started, and the
		// pipes are closed so the failure leaves no half-open worker behind.
		_ = stdin.Close()
		_ = stdout.Close()
		return nil, fmt.Errorf("worker: start %s under a process tree: %w", spec.Python, err)
	}

	return &Process{
		pid:    tree.PID(),
		stdin:  stdin,
		stdout: stdout,
		wait: func() error {
			err := tree.Wait()
			_ = tree.Close()
			return err
		},
		kill: func() error {
			_, killErr := tree.Kill(0)
			return killErr
		},
	}, nil
}
