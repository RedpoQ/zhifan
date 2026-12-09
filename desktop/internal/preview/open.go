package preview

import (
	"errors"
	"os/exec"
)

// This file is the OS hand-off: the shell's own, not the renderer's.
//
// `docs/MYGO_HOST_CONTRACT.md` §3.3 C3 replaces `tauri_plugin_shell`'s Rust-side
// `open` with `os/exec` plus a platform opener (Windows `rundll32`/ShellExecute,
// macOS `open`, Linux `xdg-open`), and keeps the requirement that **only an
// already-validated path** is passed. There is no URL, no argument string and no
// shelf of generic openers: the caller's document is validated, written, and
// re-validated ([EnsureOpenTarget]) before this runs.
//
// The child is detached: the browser must outlive the click, so the app waits for
// nothing and holds no handle.

// errNoOpener reports a platform whose handler this package does not know.
var errNoOpener = errors.New("preview: no default handler on the PATH")

// OpenInDefaultBrowser hands one already-stored preview to the system's default
// handler.
//
// It refuses anything [EnsureOpenTarget] refuses, and reports [ErrUnavailable]
// when the platform handler cannot be started. Nothing else about the failure
// leaves the package: the page shows a bounded message, not a path or an OS error.
func OpenInDefaultBrowser(dir, path string) error {
	if err := EnsureOpenTarget(dir, path); err != nil {
		return err
	}
	cmd, err := openCommand(path)
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return ErrUnavailable
	}
	// Detached: wait in the background so the process does not linger as a zombie
	// while the browser runs, and never block the caller on it.
	go func() { _ = cmd.Wait() }()
	return nil
}

// openCommand builds the detached process that opens path.
//
// Only the path travels: the argument vector comes from the platform file, and
// nothing is passed through a shell.
func openCommand(path string) (*exec.Cmd, error) {
	program := openerProgram()
	args := openerArgs(path)
	if program == "" || args == nil {
		return nil, errNoOpener
	}
	if _, err := exec.LookPath(program); err != nil {
		return nil, errNoOpener
	}
	cmd := exec.Command(program, args...)
	cmd.SysProcAttr = openerSysProcAttr()
	return cmd, nil
}

// openerAvailable reports whether the platform handler is on the PATH.
func openerAvailable() bool {
	program := openerProgram()
	if program == "" {
		return false
	}
	_, err := exec.LookPath(program)
	return err == nil
}
