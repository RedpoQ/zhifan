//go:build unix && !linux

package proctree

import (
	"errors"
	"syscall"
)

// macOS and the BSDs have a process group but no /proc, so the tree can be
// signalled and probed but not enumerated. That is the whole of what
// `docs/MYGO_HOST_CONTRACT.md` §3.4 F2 asks of these targets: build, contain,
// terminate — the release target is Windows.

func (posixGuardian) list(int) ([]Process, error) {
	return nil, ErrSnapshotUnsupported
}

// empty probes the group with signal 0: a group that still has a member answers,
// and one whose last member is gone reports ESRCH. EPERM means the group exists
// but is not ours to signal, which still means it is not empty.
func (posixGuardian) empty(root int) (bool, error) {
	if root <= 0 {
		return true, nil
	}
	err := syscall.Kill(-root, 0)
	switch {
	case err == nil, errors.Is(err, syscall.EPERM):
		return false, nil
	case errors.Is(err, syscall.ESRCH):
		return true, nil
	default:
		return false, err
	}
}
