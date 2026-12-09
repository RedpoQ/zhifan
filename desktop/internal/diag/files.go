package diag

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
)

// The on-disk lifecycle, as `docs/DIAGNOSTIC_LOGS.md` §2/§4 records it for the
// Tauri shell: same file name, same caps, same rotation, so a support
// instruction written for the old shell still describes the new one.
const (
	// LogFileName is the active file inside the application log directory.
	LogFileName = "zhifan-desktop.log"
	// MaxFileBytes caps the active file; rotation starts before exceeding it.
	MaxFileBytes uint64 = 512 * 1024
	// MaxRotatedFiles is how many archives are kept next to the active file.
	MaxRotatedFiles = 3
	// MaxTotalBytes is the whole on-disk budget: active file plus archives.
	MaxTotalBytes uint64 = MaxFileBytes * (1 + MaxRotatedFiles)
	// MaxLogLineBytes is the hard cap for a single rendered line. Nothing longer
	// is persisted.
	MaxLogLineBytes = 512
)

// ErrLineTooLong rejects a rendered line over [MaxLogLineBytes].
var ErrLineTooLong = errors.New("diag: line exceeds the single-line cap")

// ErrOverCap reports that the active file is still over [MaxFileBytes] after a
// rotation, so appending would grow a file past the budget.
var ErrOverCap = errors.New("diag: active file is still over the cap after rotation")

// fileMu serializes every mutation of the log files — append, rotation, prune,
// clear — so a concurrent clear cannot interleave with a size check plus append.
// One lock for the process, because a caller may resolve the directory more than
// once (the settings page does) and both paths must serialize.
var fileMu sync.Mutex

// ActivePath is the active file inside dir.
func ActivePath(dir string) string { return filepath.Join(dir, LogFileName) }

// RotatedPath is archive number index (1..=MaxRotatedFiles) inside dir.
func RotatedPath(dir string, index int) string {
	return filepath.Join(dir, LogFileName+"."+strconv.Itoa(index))
}

// ManagedName reports whether name is a file this package owns: the active file
// name, or that name followed by a dot and a non-empty decimal index.
//
// It is the only thing [Clear] and [PruneRetention] are allowed to delete; every
// other entry of the log directory belongs to someone else.
func ManagedName(name string) bool {
	if name == LogFileName {
		return true
	}
	index, ok := strings.CutPrefix(name, LogFileName+".")
	if !ok || index == "" {
		return false
	}
	for _, r := range index {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}

// index is the rotation number of a managed name: 0 for the active file.
func index(name string) int {
	if name == LogFileName {
		return 0
	}
	n, err := strconv.Atoi(strings.TrimPrefix(name, LogFileName+"."))
	if err != nil || n < 0 {
		return -1
	}
	return n
}

// ManagedFiles lists the files of dir that this package owns, oldest first.
//
// An unreadable directory is not an error: it has no managed files yet.
func ManagedFiles(dir string) []string {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil
	}
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		if !ManagedName(entry.Name()) {
			continue
		}
		names = append(names, entry.Name())
	}
	sort.Slice(names, func(i, j int) bool {
		left, right := index(names[i]), index(names[j])
		if left != right {
			return left < right
		}
		return names[i] < names[j]
	})
	return names
}

// Append writes one rendered line, rotating first when the active file would
// exceed [MaxFileBytes].
//
// The bound is enforced, not best-effort: when the active file is already at or
// above the cap and rotation cannot complete, the line is dropped and the error
// is returned instead of appending to an over-sized file. Filesystem errors are
// returned, never panicked: diagnostics must not take the app down.
func Append(dir, line string) error {
	fileMu.Lock()
	defer fileMu.Unlock()
	return appendLocked(dir, line)
}

// appendLocked is [Append] for a caller that already holds the lock.
func appendLocked(dir, line string) error {
	// A rendered event is tiny by construction; anything larger is a bug and must
	// not be persisted.
	if len(line) > MaxLogLineBytes {
		return ErrLineTooLong
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	active := ActivePath(dir)
	size := fileSize(active)

	// Rotate when this line would overflow, and also when an over-sized file was
	// left behind (by an older build, say): never append past the cap.
	needsRotation := size+uint64(len(line)) > MaxFileBytes
	oversized := size > MaxFileBytes
	if needsRotation || oversized {
		if err := rotate(dir); err != nil {
			return err
		}
		// If rotation could not remove the over-sized file, refuse to grow it.
		if remaining := fileSize(active); remaining+uint64(len(line)) > MaxFileBytes {
			return ErrOverCap
		}
	}

	file, err := os.OpenFile(active, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	defer file.Close()
	_, err = file.WriteString(line)
	return err
}

func rotate(dir string) error {
	if MaxRotatedFiles == 0 {
		return ignoreMissing(removeManagedFile(ActivePath(dir)))
	}
	// Drop the oldest archive, shift the rest down, promote the active file.
	// Any real failure aborts rotation so the caller can skip the write.
	if err := ignoreMissing(removeManagedFile(RotatedPath(dir, MaxRotatedFiles))); err != nil {
		return err
	}
	for i := MaxRotatedFiles - 1; i >= 1; i-- {
		from := RotatedPath(dir, i)
		info, err := os.Lstat(from)
		if err != nil || info.IsDir() {
			continue
		}
		if err := ignoreMissing(os.Rename(from, RotatedPath(dir, i+1))); err != nil {
			return err
		}
	}
	return ignoreMissing(os.Rename(ActivePath(dir), RotatedPath(dir, 1)))
}

// ErrNotAFile reports a managed name that is a directory.
//
// It exists so rotation and clearing treat the two as different things: an empty
// directory that happens to carry a managed name is somebody else's data, and a
// rotation that deleted it would report success while the archive it was supposed
// to make room for never appeared.
var ErrNotAFile = errors.New("diag: a managed name is a directory, not a file")

// removeManagedFile removes one managed file and refuses a directory.
func removeManagedFile(path string) error {
	info, err := os.Lstat(path)
	if err != nil {
		return err
	}
	if info.IsDir() {
		return ErrNotAFile
	}
	return os.Remove(path)
}

// ignoreMissing treats a missing source as success and passes anything else on.
func ignoreMissing(err error) error {
	if err == nil || errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	return err
}

// PruneRetention removes archives past [MaxRotatedFiles], so a shrunken policy
// still converges on the next start. Unrelated files are left alone.
func PruneRetention(dir string) {
	fileMu.Lock()
	defer fileMu.Unlock()
	pruneRetentionLocked(dir)
}

func pruneRetentionLocked(dir string) {
	for _, name := range ManagedFiles(dir) {
		if index(name) > MaxRotatedFiles {
			_ = os.Remove(filepath.Join(dir, name))
		}
	}
}

// File is one persisted diagnostic file.
type File struct {
	Name  string
	Bytes uint64
}

// Inventory is the bounded, read-only view of the persisted history.
type Inventory struct {
	Files      []File
	TotalBytes uint64
}

// ReadInventory reports the managed files of dir, oldest first.
//
// The Files slice is never nil, so a binding that maps it onto a TypeScript
// array answers `[]` rather than `null` (`docs/MYGO_HOST_CONTRACT.md` §5.1 B5).
func ReadInventory(dir string) Inventory {
	fileMu.Lock()
	defer fileMu.Unlock()
	inventory := Inventory{Files: []File{}}
	for _, name := range ManagedFiles(dir) {
		if index(name) > MaxRotatedFiles {
			continue
		}
		info, err := os.Stat(filepath.Join(dir, name))
		if err != nil || info.IsDir() {
			continue
		}
		inventory.Files = append(inventory.Files, File{Name: name, Bytes: uint64(info.Size())})
		inventory.TotalBytes += uint64(info.Size())
	}
	return inventory
}

// Clear removes every managed diagnostic file and reports how many went.
//
// Only names [ManagedName] accepts are candidates, so a file the app did not
// write — a note a user dropped in the directory, say — is never deleted. An
// unreadable directory has nothing to clear and is not an error.
func Clear(dir string) (int, error) {
	fileMu.Lock()
	defer fileMu.Unlock()
	removed := 0
	for _, name := range ManagedFiles(dir) {
		// A directory carrying a managed name is not a log file: leave it, as the
		// Tauri shell did (`fs::remove_file` refuses one).
		if err := removeManagedFile(filepath.Join(dir, name)); err == nil {
			removed++
		}
	}
	return removed, nil
}

func fileSize(path string) uint64 {
	info, err := os.Stat(path)
	if err != nil {
		return 0
	}
	return uint64(info.Size())
}

// StampLayout is the fixed-width UTC stamp every line carries:
// `2006-01-02T15:04:05.000Z`.
//
// A fixed width is what lets a reader (and the tests) treat the rest of the line
// as the payload.
const StampLayout = "2006-01-02T15:04:05.000Z"
