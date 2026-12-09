//go:build windows

package proctree

import (
	"errors"
	"fmt"
	"os/exec"
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
)

// createSuspended is CREATE_SUSPENDED: the child is created with its initial
// thread suspended, so it cannot run a single instruction — and therefore cannot
// start a child of its own — before it has been put in the job.
const createSuspended = 0x00000004

// stillActive is STILL_ACTIVE, the exit code a running process reports.
const stillActive = 259

// The two job calls whose failure means "this machine cannot contain a tree".
// They are variables so the fail-closed branch of A9 can be exercised on a machine
// where they always succeed.
var (
	createJobObject = windows.CreateJobObject
	assignToJob     = windows.AssignProcessToJobObject
)

// windowsGuardian contains a tree with a Job Object.
//
// The job is created with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, so the containment
// outlives this process's attention: whoever closes the last handle — a normal
// Close, a crash of the host, or the kernel tidying up a dead process — terminates
// every process still inside. That is the guarantee the Tauri shell got from
// `winapi` and the reason A9 cannot be met with os/exec alone.
type windowsGuardian struct {
	job windows.Handle
}

func platformGuardian() (guardian, error) {
	job, err := createJobObject(nil, nil)
	if err != nil {
		return nil, fmt.Errorf("%w: CreateJobObject: %v", ErrUnmanaged, err)
	}
	limits := windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION{}
	limits.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	if _, err := windows.SetInformationJobObject(
		job,
		windows.JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&limits)),
		uint32(unsafe.Sizeof(limits)),
	); err != nil {
		_ = windows.CloseHandle(job)
		return nil, fmt.Errorf("%w: SetInformationJobObject(KILL_ON_JOB_CLOSE): %v", ErrUnmanaged, err)
	}
	return &windowsGuardian{job: job}, nil
}

func (g *windowsGuardian) prepare(cmd *exec.Cmd) {
	if cmd.SysProcAttr == nil {
		cmd.SysProcAttr = &syscall.SysProcAttr{}
	}
	// CREATE_SUSPENDED closes the window A9 is about: a child that is already
	// running can start its own child while the host is still assigning it to the
	// job, and that grandchild would be outside the containment forever.
	//
	// CREATE_NEW_PROCESS_GROUP gives the tree its own console group so the
	// cooperative CTRL_BREAK of Kill can be aimed at it. It does not create a
	// console and does not open a window: a windowless host passes no console on,
	// and the request simply fails there (see request).
	cmd.SysProcAttr.CreationFlags |= createSuspended | syscall.CREATE_NEW_PROCESS_GROUP
}

func (g *windowsGuardian) adopt(cmd *exec.Cmd) error {
	pid := cmd.Process.Pid
	handle, err := windows.OpenProcess(
		windows.PROCESS_SET_QUOTA|windows.PROCESS_TERMINATE|windows.PROCESS_QUERY_LIMITED_INFORMATION,
		false,
		uint32(pid),
	)
	if err != nil {
		return fmt.Errorf("%w: open process %d: %v", ErrUnmanaged, pid, err)
	}
	defer windows.CloseHandle(handle)
	if err := assignToJob(g.job, handle); err != nil {
		return fmt.Errorf("%w: AssignProcessToJobObject(%d): %v", ErrUnmanaged, pid, err)
	}
	if err := resumeSuspended(pid); err != nil {
		return fmt.Errorf("%w: resume process %d: %v", ErrUnmanaged, pid, err)
	}
	return nil
}

func (g *windowsGuardian) list(int) ([]Process, error) {
	return g.live()
}

func (g *windowsGuardian) empty(int) (bool, error) {
	members, err := g.live()
	if err != nil {
		return false, err
	}
	return len(members) == 0, nil
}

// request asks the tree to stop on its own by breaking into its console group.
//
// A host without a console — the release desktop window — cannot send this, and
// the call fails with "no console". That is not an error Kill has to report: the
// grace window still applies, and whatever survives it is collected by the hard
// kill, which is what the escalation result tells the caller.
func (g *windowsGuardian) request(root int) error {
	if root <= 0 {
		return errors.New("proctree: no process group to signal")
	}
	members, err := g.live()
	if err != nil || len(members) == 0 {
		return err
	}
	return windows.GenerateConsoleCtrlEvent(windows.CTRL_BREAK_EVENT, uint32(root))
}

func (g *windowsGuardian) kill(int) error {
	return windows.TerminateJobObject(g.job, 1)
}

func (g *windowsGuardian) release() error {
	if g.job == 0 || g.job == windows.InvalidHandle {
		return nil
	}
	job := g.job
	g.job = 0
	// Closing the last handle to a KILL_ON_JOB_CLOSE job terminates everything
	// still inside it: this is the safety net for a caller that closed without
	// killing, and it is why a leaked Tree cannot leak processes.
	return windows.CloseHandle(job)
}

// live returns the running processes the job currently holds.
//
// The job lists a process until the kernel finishes tearing it down, so the exit
// code is checked per pid: a snapshot that says "still in the job" must not make
// Kill wait for, or report, a process that is already gone.
func (g *windowsGuardian) live() ([]Process, error) {
	pids, err := g.jobPIDList()
	if err != nil {
		return nil, err
	}
	members := make([]Process, 0, len(pids))
	for _, pid := range pids {
		if aliveWindowsProcess(pid) {
			members = append(members, Process{PID: int(pid)})
		}
	}
	return members, nil
}

// jobPIDList reads JOBOBJECT_BASIC_PROCESS_ID_LIST, growing the buffer until it is
// large enough for every assigned process.
//
// The layout is two DWORDs — NumberOfAssignedProcesses, NumberOfProcessIdsInList —
// followed by ProcessIdList, whose elements are ULONG_PTR: eight bytes on amd64,
// not four. Reading the list as consecutive DWORDs would return every other pid and
// silently drop half the tree, which is why the stride is computed from the real
// element size instead of assumed.
//
// A truncated list comes back as success with fewer ids than assigned, so the
// assigned count — not the returned count — decides whether another round is needed.
func (g *windowsGuardian) jobPIDList() ([]uint32, error) {
	// headerDwords is the two DWORDs before the array; stride is the array element
	// size expressed in DWORDs.
	const headerDwords = 2
	stride := int(unsafe.Sizeof(uintptr(0)) / unsafe.Sizeof(uint32(0)))
	capacity := uint32(64)
	for attempt := 0; attempt < 8; attempt++ {
		buffer := make([]uint32, headerDwords+stride*int(capacity))
		var returned uint32
		err := windows.QueryInformationJobObject(
			g.job,
			windows.JobObjectBasicProcessIdList,
			uintptr(unsafe.Pointer(&buffer[0])),
			uint32(len(buffer))*uint32(unsafe.Sizeof(buffer[0])),
			&returned,
		)
		if err != nil {
			return nil, err
		}
		assigned, listed := buffer[0], buffer[1]
		if assigned > capacity || listed > capacity {
			capacity = assigned + 8
			continue
		}
		pids := make([]uint32, 0, listed)
		for index := uint32(0); index < listed; index++ {
			pids = append(pids, buffer[headerDwords+stride*int(index)])
		}
		return pids, nil
	}
	return nil, errors.New("proctree: the job's process list kept growing while it was read")
}

// resumeSuspended starts the initial thread of a process created with
// CREATE_SUSPENDED.
//
// os/exec does not expose the thread handle CreateProcess returned, so the thread
// is found by snapshot. Naming one thread is safe only because the process is
// suspended and has therefore executed nothing: it has exactly one thread, because
// it cannot have created another.
func resumeSuspended(pid int) error {
	snapshot, err := windows.CreateToolhelp32Snapshot(windows.TH32CS_SNAPTHREAD, 0)
	if err != nil {
		return err
	}
	defer windows.CloseHandle(snapshot)
	var entry windows.ThreadEntry32
	for err := thread32First(snapshot, &entry); err == nil; err = thread32Next(snapshot, &entry) {
		if int(entry.OwnerProcessID) != pid {
			continue
		}
		thread, err := windows.OpenThread(windows.THREAD_SUSPEND_RESUME, false, entry.ThreadID)
		if err != nil {
			return err
		}
		defer windows.CloseHandle(thread)
		if _, err := windows.ResumeThread(thread); err != nil {
			return err
		}
		return nil
	}
	return errors.New("no thread of the suspended process was found")
}

func thread32First(snapshot windows.Handle, entry *windows.ThreadEntry32) error {
	entry.Size = uint32(unsafe.Sizeof(*entry))
	return windows.Thread32First(snapshot, entry)
}

func thread32Next(snapshot windows.Handle, entry *windows.ThreadEntry32) error {
	entry.Size = uint32(unsafe.Sizeof(*entry))
	return windows.Thread32Next(snapshot, entry)
}

// aliveWindowsProcess reports whether pid names a running process.
func aliveWindowsProcess(pid uint32) bool {
	handle, err := windows.OpenProcess(windows.PROCESS_QUERY_LIMITED_INFORMATION, false, pid)
	if err != nil {
		return false
	}
	defer windows.CloseHandle(handle)
	var code uint32
	if err := windows.GetExitCodeProcess(handle, &code); err != nil {
		return false
	}
	return code == stillActive
}
