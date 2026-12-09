//go:build linux

package proctree

import (
	"os"
	"strconv"
	"strings"
)

// The descendant probe for a process group, read from /proc.
//
// The group is the tree: a child that inherited the group id is in the tree, and
// one that started its own group left it — which is the same boundary the
// negative-pid signal has, so Snapshot and Kill never disagree about what belongs
// to the tree.

func (posixGuardian) list(root int) ([]Process, error) {
	return processesInGroup(root)
}

func (posixGuardian) empty(root int) (bool, error) {
	members, err := processesInGroup(root)
	if err != nil {
		return false, err
	}
	return len(members) == 0, nil
}

// processesInGroup returns the live members of process group pgid.
//
// Zombies and dead-but-unreaped tasks are left out: they hold no resources, cannot
// be signalled into stopping, and are removed by whichever process reaps them. A
// tree whose only members are zombies has already ended.
func processesInGroup(pgid int) ([]Process, error) {
	if pgid <= 0 {
		return nil, nil
	}
	entries, err := os.ReadDir("/proc")
	if err != nil {
		return nil, err
	}
	members := make([]Process, 0, 4)
	for _, entry := range entries {
		pid, err := strconv.Atoi(entry.Name())
		if err != nil {
			continue
		}
		stat, ok := readStat(pid)
		if !ok {
			// The process exited between the directory read and this open.
			continue
		}
		if stat.group != pgid || stat.dead() {
			continue
		}
		members = append(members, Process{PID: pid})
	}
	return members, nil
}

// procStat is the part of /proc/<pid>/stat this package reads.
type procStat struct {
	state byte
	group int
}

func (stat procStat) dead() bool {
	// Z is a zombie, X and x are dead tasks. Everything else, including a stopped
	// process, is still a member that a signal reaches.
	return stat.state == 'Z' || stat.state == 'X' || stat.state == 'x'
}

// readStat parses /proc/<pid>/stat.
//
// The command name is in parentheses and can itself contain spaces and
// parentheses, so the fields after it are located from the last ')' rather than by
// splitting the whole line. Field 3 is the state and field 5 the process group.
func readStat(pid int) (procStat, bool) {
	raw, err := os.ReadFile("/proc/" + strconv.Itoa(pid) + "/stat")
	if err != nil {
		return procStat{}, false
	}
	line := string(raw)
	end := strings.LastIndexByte(line, ')')
	if end < 0 || end+2 > len(line) {
		return procStat{}, false
	}
	fields := strings.Fields(line[end+1:])
	// fields[0] is the state (it follows the ') '), fields[2] the process group.
	if len(fields) < 3 {
		return procStat{}, false
	}
	group, err := strconv.Atoi(fields[2])
	if err != nil {
		return procStat{}, false
	}
	return procStat{state: fields[0][0], group: group}, true
}
