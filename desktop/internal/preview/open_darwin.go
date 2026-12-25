//go:build darwin

package preview

import "syscall"

// openerProgram is LaunchServices' command line entry point.
func openerProgram() string { return "/usr/bin/open" }

// openerArgs is the one validated path; `open` applies the system's association
// for `.html`.
func openerArgs(path string) []string { return []string{path} }

// openerSysProcAttr leaves the child in the app's process group: `open` exits as
// soon as LaunchServices has the document, so there is nothing to detach from.
func openerSysProcAttr() *syscall.SysProcAttr { return nil }
