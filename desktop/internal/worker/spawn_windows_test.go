//go:build windows

package worker

import (
	"os/exec"
	"testing"
)

func TestConfigureWindowlessChildSetsCreateNoWindow(t *testing.T) {
	cmd := exec.Command("cmd")
	configureWindowlessChild(cmd)
	if cmd.SysProcAttr == nil {
		t.Fatal("SysProcAttr is nil after configureWindowlessChild")
	}
	if cmd.SysProcAttr.CreationFlags&createNoWindow == 0 {
		t.Fatalf("CreationFlags = %#x, want CREATE_NO_WINDOW set", cmd.SysProcAttr.CreationFlags)
	}
}
