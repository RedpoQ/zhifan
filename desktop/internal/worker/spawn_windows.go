//go:build windows

package worker

import (
	"os/exec"
	"syscall"
)

// createNoWindow is CREATE_NO_WINDOW: the child is a console application that
// runs without a console window. Without it a GUI host has no console to pass
// on, so a console child allocates its own visible window (found on the Windows
// first-launch check).
const createNoWindow = 0x08000000

// configureWindowlessChild applies the windowed-child creation flag.
// proctree.Start adds CREATE_SUSPENDED and the process group on top of it before
// the child is resumed.
func configureWindowlessChild(cmd *exec.Cmd) {
	if cmd.SysProcAttr == nil {
		cmd.SysProcAttr = &syscall.SysProcAttr{}
	}
	cmd.SysProcAttr.CreationFlags |= createNoWindow
}
