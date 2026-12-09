package diag

import (
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

// tempDir is a throwaway log directory: no test touches the real application log
// directory.
func tempDir(t *testing.T) string {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "logs")
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatalf("create temp log dir: %v", err)
	}
	return dir
}

// sizes is the name and byte length of every regular file of dir, sorted.
func sizes(t *testing.T, dir string) map[string]uint64 {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("read log dir: %v", err)
	}
	out := make(map[string]uint64, len(entries))
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		names = append(names, entry.Name())
	}
	sort.Strings(names)
	for _, name := range names {
		info, err := os.Stat(filepath.Join(dir, name))
		if err != nil {
			continue
		}
		if info.IsDir() {
			continue
		}
		out[name] = uint64(info.Size())
	}
	return out
}

func TestRotationBoundsEveryFileAndTheTotalHistory(t *testing.T) {
	dir := tempDir(t)
	line := strings.Repeat("x", 400) + "\n"

	// Push well past the total budget: the active file plus three archives.
	writes := int(MaxFileBytes*8/uint64(len(line))) + 4
	for i := 0; i < writes; i++ {
		if err := Append(dir, line); err != nil {
			t.Fatalf("append %d: %v", i, err)
		}
	}

	files := sizes(t, dir)
	if len(files) > 1+MaxRotatedFiles {
		t.Errorf("retention must cap the number of files: %v", files)
	}
	if _, ok := files[LogFileName]; !ok {
		t.Errorf("the active file must always exist: %v", files)
	}
	var total uint64
	for name, bytes := range files {
		if bytes > MaxFileBytes {
			t.Errorf("%s exceeded the per-file cap: %d", name, bytes)
		}
		total += bytes
	}
	if total > MaxTotalBytes {
		t.Errorf("total on-disk history exceeded the budget: %d", total)
	}
	if len(files) != 1+MaxRotatedFiles {
		t.Errorf("a full history should retain the active file and every archive: %v", files)
	}
	// The oldest archive is the one dropped: `.4` must never appear.
	if _, ok := files[LogFileName+".4"]; ok {
		t.Errorf("rotation must not create archives past the retention limit: %v", files)
	}
}

func TestRetentionPruneRemovesHistoryPastThePolicy(t *testing.T) {
	dir := tempDir(t)
	stale := filepath.Join(dir, LogFileName+".7")
	if err := os.WriteFile(stale, []byte("stale"), 0o644); err != nil {
		t.Fatal(err)
	}
	unrelated := filepath.Join(dir, "notes.txt")
	if err := os.WriteFile(unrelated, []byte("keep me"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := Append(dir, testStamp+" INFO process.start\n"); err != nil {
		t.Fatal(err)
	}

	PruneRetention(dir)

	if _, err := os.Stat(stale); !os.IsNotExist(err) {
		t.Error("archives past retention must be pruned")
	}
	if _, err := os.Stat(unrelated); err != nil {
		t.Error("unrelated files must be left alone")
	}
	if got := len(ReadInventory(dir).Files); got != 1 {
		t.Errorf("inventory has %d files, want 1", got)
	}
}

func TestInventoryReportsOnlyManagedFiles(t *testing.T) {
	dir := tempDir(t)
	active := testStamp + " INFO process.start\n"
	if err := Append(dir, active); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, LogFileName+".1"), []byte("abc"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "notes.txt"), []byte("not a log"), 0o644); err != nil {
		t.Fatal(err)
	}

	inventory := ReadInventory(dir)
	names := make([]string, 0, len(inventory.Files))
	for _, file := range inventory.Files {
		names = append(names, file.Name)
	}
	sort.Strings(names)
	want := []string{LogFileName, LogFileName + ".1"}
	if strings.Join(names, ",") != strings.Join(want, ",") {
		t.Errorf("inventory names = %v, want %v", names, want)
	}
	if inventory.TotalBytes != uint64(len(active)+3) {
		t.Errorf("total bytes = %d, want %d", inventory.TotalBytes, len(active)+3)
	}
}

// B5 of the binding contract: a nil slice marshals to `null`, and the settings
// page calls `.length` on it. An empty directory must read back as `[]`.
func TestEmptyInventoryIsAnEmptySlice(t *testing.T) {
	inventory := ReadInventory(tempDir(t))
	if inventory.Files == nil {
		t.Fatal("Files must be an empty slice, not nil")
	}
	if len(inventory.Files) != 0 || inventory.TotalBytes != 0 {
		t.Errorf("inventory = %+v, want empty", inventory)
	}
}

func TestClearRemovesManagedFilesAndKeepsTheRest(t *testing.T) {
	dir := tempDir(t)
	if err := Append(dir, testStamp+" INFO process.start\n"); err != nil {
		t.Fatal(err)
	}
	for _, archive := range []string{LogFileName + ".1", LogFileName + ".2"} {
		if err := os.WriteFile(filepath.Join(dir, archive), []byte("abc"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	unrelated := filepath.Join(dir, "notes.txt")
	if err := os.WriteFile(unrelated, []byte("keep me"), 0o644); err != nil {
		t.Fatal(err)
	}

	removed, err := Clear(dir)
	if err != nil {
		t.Fatalf("clear logs: %v", err)
	}
	if removed != 3 {
		t.Errorf("removed %d files, want 3", removed)
	}
	if _, err := os.Stat(unrelated); err != nil {
		t.Error("an unmanaged file must survive a clear")
	}
	if got := len(ReadInventory(dir).Files); got != 0 {
		t.Errorf("inventory has %d files after a clear, want 0", got)
	}
}

// Only names this package writes are managed: a note a user dropped into the log
// directory, or a look-alike, must never be deleted by a clear.
func TestManagedNameIsTheOnlyThingClearTouches(t *testing.T) {
	managed := []string{LogFileName, LogFileName + ".1", LogFileName + ".12"}
	for _, name := range managed {
		if !ManagedName(name) {
			t.Errorf("%q must be managed", name)
		}
	}
	unmanaged := []string{
		"",
		"zhifan-desktop.logx",
		LogFileName + ".",
		LogFileName + ".one",
		LogFileName + ".1.tmp",
		"notes.txt",
		"zhifan-leading.log",
	}
	for _, name := range unmanaged {
		if ManagedName(name) {
			t.Errorf("%q must not be managed", name)
		}
	}
}

func TestUnavailableDirectoryNeverPanics(t *testing.T) {
	// A regular file where a directory is expected: every write is a refused
	// no-op instead of taking the app down.
	blocked := filepath.Join(t.TempDir(), "blocked")
	if err := os.WriteFile(blocked, []byte("not a directory"), 0o644); err != nil {
		t.Fatal(err)
	}

	if err := Append(blocked, testStamp+" INFO process.start\n"); err == nil {
		t.Error("an unusable log directory must reject writes")
	}
	if got := len(ReadInventory(blocked).Files); got != 0 {
		t.Errorf("inventory has %d files, want 0", got)
	}
	removed, err := Clear(blocked)
	if err != nil || removed != 0 {
		t.Errorf("clear on an unusable directory = %d, %v", removed, err)
	}
	if err := Init(filepath.Join(blocked, "logs")); err == nil {
		t.Error("Init must report a directory it cannot create")
	}
}

func TestAppendRejectsLinesOverTheSingleLineCap(t *testing.T) {
	dir := tempDir(t)
	tooLong := strings.Repeat("y", MaxLogLineBytes) + "\n"

	err := Append(dir, tooLong)
	if err == nil {
		t.Fatal("line cap must reject")
	}
	if !strings.Contains(err.Error(), "single-line cap") {
		t.Errorf("error = %v", err)
	}
	if got := len(ReadInventory(dir).Files); got != 0 {
		t.Errorf("inventory has %d files, want 0", got)
	}

	// Exactly at the cap is still one line; the renderer never reaches it.
	atCap := strings.Repeat("z", MaxLogLineBytes-1) + "\n"
	if err := Append(dir, atCap); err != nil {
		t.Errorf("a line at the cap must be accepted: %v", err)
	}
}

func TestOversizedExistingFileIsRotatedInsteadOfGrown(t *testing.T) {
	dir := tempDir(t)
	// A file left behind by a previous unbounded implementation.
	legacy := make([]byte, MaxFileBytes*2)
	for i := range legacy {
		legacy[i] = 'z'
	}
	if err := os.WriteFile(ActivePath(dir), legacy, 0o644); err != nil {
		t.Fatal(err)
	}

	line := testStamp + " INFO process.start\n"
	if err := Append(dir, line); err != nil {
		t.Fatalf("append over a legacy file: %v", err)
	}

	active, err := os.Stat(ActivePath(dir))
	if err != nil {
		t.Fatal(err)
	}
	if uint64(active.Size()) != uint64(len(line)) {
		t.Errorf("active file is %d bytes, want %d", active.Size(), len(line))
	}
	archive, err := os.Stat(RotatedPath(dir, 1))
	if err != nil {
		t.Fatal(err)
	}
	if uint64(archive.Size()) != uint64(len(legacy)) {
		t.Errorf("archive is %d bytes, want %d", archive.Size(), len(legacy))
	}
}

func TestFailedRotationNeverAppendsPastTheCap(t *testing.T) {
	dir := tempDir(t)
	line := testStamp + " INFO process.start\n"

	// Fill the active file so the next line provably needs a rotation.
	filler := make([]byte, MaxFileBytes-uint64(len(line))+1)
	for i := range filler {
		filler[i] = 'a'
	}
	if err := os.WriteFile(ActivePath(dir), filler, 0o644); err != nil {
		t.Fatal(err)
	}
	// An un-removable oldest archive: remove on a directory fails on every
	// supported platform, so rotation must abort.
	if err := os.MkdirAll(RotatedPath(dir, MaxRotatedFiles), 0o755); err != nil {
		t.Fatal(err)
	}

	if err := Append(dir, line); err == nil {
		t.Error("append must fail when the rotation step cannot complete")
	}
	active, err := os.Stat(ActivePath(dir))
	if err != nil {
		t.Fatal(err)
	}
	if uint64(active.Size()) != uint64(len(filler)) {
		t.Errorf("a failed rotation grew the active file to %d, want %d", active.Size(), len(filler))
	}
	if uint64(active.Size()) > MaxFileBytes {
		t.Errorf("the active file is over the cap: %d", active.Size())
	}
}
