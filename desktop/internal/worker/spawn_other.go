//go:build !windows

package worker

import "os/exec"

func configureWindowlessChild(*exec.Cmd) {}
