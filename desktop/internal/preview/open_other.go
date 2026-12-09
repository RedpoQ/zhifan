//go:build !windows && !darwin && !linux && !freebsd && !netbsd && !openbsd && !dragonfly

package preview

import "syscall"

// openerProgram reports that this platform has no handler this package knows.
//
// `docs/MYGO_HOST_CONTRACT.md` §3.6 F2 keeps the release matrix at Windows, with
// Linux as a buildable and verifiable channel; an unknown platform therefore fails
// closed with [ErrUnavailable] rather than guessing a command.
func openerProgram() string { return "" }

// openerArgs reports that this platform has no handler this package knows.
func openerArgs(string) []string { return nil }

// openerSysProcAttr is unused: there is no child to start.
func openerSysProcAttr() *syscall.SysProcAttr { return nil }
