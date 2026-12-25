//go:build linux || freebsd || netbsd || openbsd || dragonfly

package preview

import "syscall"

// openerProgram is the freedesktop entry point the Tauri shell's `open` crate used
// on these platforms.
func openerProgram() string { return "xdg-open" }

// openerArgs is the one validated path.
func openerArgs(path string) []string { return []string{path} }

// openerSysProcAttr gives the child its own process group, so a handler that
// outlives the app is not torn down with it.
func openerSysProcAttr() *syscall.SysProcAttr { return &syscall.SysProcAttr{Setpgid: true} }
