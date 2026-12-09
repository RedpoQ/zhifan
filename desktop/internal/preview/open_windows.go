//go:build windows

package preview

import "syscall"

// openerProgram is Windows' own file handler: what Explorer's "Open with the
// default program" ends up calling.
//
// `rundll32.exe url.dll,FileProtocolHandler` hands the path to ShellExecute
// semantics without `cmd.exe /c start`, which would re-parse the path as a command
// line and is exactly the generic-execution surface
// `docs/MYGO_HOST_CONTRACT.md` §4 N12 forbids.
func openerProgram() string { return "rundll32.exe" }

// openerArgs is the fixed verb plus the one validated path.
func openerArgs(path string) []string {
	return []string{"url.dll,FileProtocolHandler", path}
}

// openerSysProcAttr keeps the child console-free, in a process group of its own,
// so a browser window opens without a console flashing beside it and without being
// torn down with the app.
func openerSysProcAttr() *syscall.SysProcAttr {
	return &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: syscall.CREATE_NEW_PROCESS_GROUP,
	}
}
