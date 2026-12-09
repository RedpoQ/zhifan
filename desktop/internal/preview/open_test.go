package preview

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The hand-off is the boundary `docs/MYGO_HOST_CONTRACT.md` §3.3 C3 and §4 N12
// draw: the process that opens the artifact may only ever be handed one
// already-validated path, and nothing may be passed through a shell. These checks
// are pure: they build the command and read its argument vector without starting
// anything, so the suite never opens a browser (see
// `docs/EXPLAINER_HTML_EXPORT.md` §6.3 for the manual check).

func TestTheOpenerIsNotAShell(t *testing.T) {
	program := openerProgram()
	if program == "" {
		t.Skip("this platform has no handler the package knows")
	}
	for _, shell := range []string{"sh", "bash", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh"} {
		if strings.EqualFold(strings.TrimSuffix(filepath.Base(program), ".exe"), strings.TrimSuffix(shell, ".exe")) {
			t.Errorf("the opener is a shell: %q", program)
		}
	}
	if program == "start" {
		t.Error("`start` is a cmd.exe builtin and means a command line, not a path")
	}
}

func TestOnlyTheValidatedPathTravels(t *testing.T) {
	path := filepath.Join(string(filepath.Separator), "tmp", FilePrefix+strings.Repeat("a", DigestHexLen)+FileSuffix)
	args := openerArgs(path)
	if args == nil {
		t.Skip("this platform has no handler the package knows")
	}
	if len(args) == 0 {
		t.Fatal("the opener was given no path")
	}
	if args[len(args)-1] != path {
		t.Errorf("the last argument is %q, want the one path", args[len(args)-1])
	}
	// Every other argument is a fixed verb of the platform file, never data the
	// renderer could have chosen.
	for _, arg := range args[:len(args)-1] {
		if strings.Contains(arg, string(filepath.Separator)) || strings.Contains(arg, ".html") {
			t.Errorf("argument %q looks like a caller-supplied target", arg)
		}
	}
	// One path, one element: no argument string is built by joining, so no quoting
	// or splitting can reinterpret it.
	if count := strings.Count(strings.Join(args, "\x00"), path); count != 1 {
		t.Errorf("the path appears %d times in the vector", count)
	}
}

// A platform without a known handler fails closed instead of guessing a command.
func TestAnUnknownPlatformFailsClosed(t *testing.T) {
	if openerProgram() != "" {
		return
	}
	if _, err := openCommand("/tmp/x.html"); !errors.Is(err, errNoOpener) {
		t.Errorf("openCommand = %v, want %v", err, errNoOpener)
	}
	if IsOpenable() {
		t.Error("IsOpenable must be false without a handler")
	}
}

// The second check refuses a target the first check would never have produced, and
// it refuses it before the OS is asked: a rejected open starts no process.
func TestRefusedTargetsNeverReachTheOS(t *testing.T) {
	parent := t.TempDir()
	dir := filepath.Join(parent, "cache")
	written, err := Write(dir, templateDocument("handoff"))
	if err != nil {
		t.Fatalf("write preview: %v", err)
	}

	unmanaged := filepath.Join(dir, "evil.html")
	if err := os.WriteFile(unmanaged, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	outside := filepath.Join(parent, written.FileName)
	if err := os.WriteFile(outside, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	for _, target := range []string{unmanaged, outside, filepath.Join(dir, "missing-"+written.FileName)} {
		if err := OpenInDefaultBrowser(dir, target); !errors.Is(err, ErrUnavailable) {
			t.Errorf("opening %q = %v, want %v", filepath.Base(target), err, ErrUnavailable)
		}
	}
}

// IsOpenable answers "can this build preview?" without opening anything, and it
// agrees with the platform file.
func TestIsOpenableMatchesThePlatformHandler(t *testing.T) {
	program := openerProgram()
	if program == "" {
		if IsOpenable() {
			t.Error("IsOpenable must be false on a platform without a handler")
		}
		return
	}
	if _, err := os.Stat(program); err != nil {
		// A bare command name is resolved on the PATH; the platform file only names
		// an absolute path for macOS.
		if filepath.IsAbs(program) {
			t.Skipf("%s does not exist here", program)
		}
	}
	// Present or not, the two answers must not contradict each other: IsOpenable is
	// openCommand's precondition, and that is what keeps a preview from failing
	// after it already wrote the file.
	_, err := openCommand(filepath.Join(string(filepath.Separator), "tmp", FilePrefix+strings.Repeat("b", DigestHexLen)+FileSuffix))
	if (err == nil) != IsOpenable() {
		t.Errorf("openCommand error %v disagrees with IsOpenable %v", err, IsOpenable())
	}
}
