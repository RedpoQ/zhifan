//go:build unix

package proctree

import (
	"fmt"
	"os/exec"
	"syscall"
)

// readPgid is the process-group probe.
//
// It is a variable so a test can make the platform report a child that is not the
// leader of its own group — the state in which this package cannot signal the
// descendants — on a machine where Setpgid never fails. That is the only way to
// exercise the fail-closed branch on Linux.
var readPgid = syscall.Getpgid

// posixGuardian contains a tree with a process group: the root leads the group and
// every descendant that does not start a group of its own stays in it, so one
// negative-pid signal reaches all of them.
//
// It holds no handle: a process group exists exactly as long as it has a member,
// which is why Kill keeps working after the root itself has exited.
type posixGuardian struct{}

func platformGuardian() (guardian, error) { return posixGuardian{}, nil }

func (posixGuardian) prepare(cmd *exec.Cmd) {
	if cmd.SysProcAttr == nil {
		cmd.SysProcAttr = &syscall.SysProcAttr{}
	}
	// Go calls setpgid in the child between fork and exec, so a failure surfaces
	// as an error from cmd.Start() and no process is left behind: the ordering
	// that containment needs is a property of the spawn, not a second step here.
	cmd.SysProcAttr.Setpgid = true
}

func (posixGuardian) adopt(cmd *exec.Cmd) error {
	pid := cmd.Process.Pid
	pgid, err := readPgid(pid)
	if err != nil {
		return fmt.Errorf("%w: getpgid(%d): %v", ErrUnmanaged, pid, err)
	}
	if pgid != pid {
		return fmt.Errorf("%w: process %d leads process group %d, so its descendants cannot be signalled",
			ErrUnmanaged, pid, pgid)
	}
	return nil
}

func (posixGuardian) request(root int) error {
	if root <= 0 {
		return syscall.ESRCH
	}
	return syscall.Kill(-root, syscall.SIGTERM)
}

func (posixGuardian) kill(root int) error {
	if root <= 0 {
		return syscall.ESRCH
	}
	return syscall.Kill(-root, syscall.SIGKILL)
}

func (posixGuardian) release() error { return nil }
