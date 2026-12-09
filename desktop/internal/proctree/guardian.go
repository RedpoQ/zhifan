package proctree

import (
	"errors"
	"os/exec"
	"syscall"
)

// guardian is the platform's containment for one tree: a Windows Job Object or a
// POSIX process group the root leads.
//
// It is an interface rather than a build-tagged struct so the fail-closed rule of
// A9 ("a tree that cannot be contained must not run") is one code path in
// proctree.go that both platforms exercise, and so a test can make the platform
// refuse on any machine. The implementation is never chosen at run time: exactly
// one guardian type is compiled per platform.
type guardian interface {
	// prepare configures cmd before the process exists. It must not overwrite a
	// caller's SysProcAttr: it adds only the flags containment needs.
	prepare(cmd *exec.Cmd)

	// adopt attaches the freshly started child to the containment and makes it
	// runnable. Returning an error means the child must be destroyed; Start does
	// that before it reports the failure.
	adopt(cmd *exec.Cmd) error

	// list reports the live processes currently inside the tree.
	list(root int) ([]Process, error)

	// empty reports whether the tree currently holds no live process.
	empty(root int) (bool, error)

	// request asks the tree to stop on its own (SIGTERM to the group, CTRL_BREAK
	// to the Windows process group).
	request(root int) error

	// kill terminates every process in the tree without further notice.
	kill(root int) error

	// release drops the containment handle. It is called at most once per Tree.
	release() error
}

// newGuardian obtains the platform's containment.
//
// It is a variable, not a direct call, so a test can make the platform refuse on
// a machine where it never refuses: the rule that a tree which cannot be
// contained must not run (A9) is enforced once, in Start, and that one branch has
// to be reachable by a test on the machine that runs the suite.
var newGuardian = platformGuardian

// ignoreMissing drops the "there is no such process group" answer.
//
// It is what makes Kill safe on an already dead tree: the group is gone, which is
// the outcome the caller asked for. No other error is dropped — an EINVAL from a
// bad signal or a handle failure means this package is broken and has to be seen.
func ignoreMissing(err error) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, syscall.ESRCH) {
		return nil
	}
	return err
}
