package preview

import (
	"errors"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

// Every case gets its own throwaway directory under the test's temp dir; nothing
// here touches the real application cache, and nothing here launches a browser.
// What these tests pin down is the exact bytes written to disk — including the
// shell-injected CSP meta — plus the hand-off target. Launching a real browser is
// a manual check (`docs/EXPLAINER_HTML_EXPORT.md` §6.3).

func tempDir(t *testing.T) string {
	t.Helper()
	return filepath.Join(t.TempDir(), "explainer-preview")
}

// templateDocument is the shape the frontend template emits: doctype, no scripts,
// escaped content.
func templateDocument(marker string) string {
	return `<!doctype html>` + "\n" +
		`<html lang="zh-CN">` + "\n" +
		`<head><meta charset="utf-8" /><title>` + marker + `</title></head>` + "\n" +
		`<body><main><h1>` + marker + `</h1><p>已转义 &amp; 安全</p></main></body>` + "\n" +
		`</html>`
}

func dirNames(t *testing.T, dir string) []string {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatalf("read preview dir: %v", err)
	}
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		names = append(names, entry.Name())
	}
	sort.Strings(names)
	return names
}

func TestEmptyAndOversizedDocumentsAreRejectedBeforeAnyWrite(t *testing.T) {
	dir := tempDir(t)

	if _, err := Write(dir, ""); !errors.Is(err, ErrEmpty) {
		t.Errorf("empty document = %v, want %v", err, ErrEmpty)
	}

	huge := templateDocument("big") + strings.Repeat("x", MaxArtifactBytes)
	if _, err := Write(dir, huge); !errors.Is(err, ErrTooLarge) {
		t.Errorf("oversized document = %v, want %v", err, ErrTooLarge)
	}

	// Nothing reached the disk: validation happens before the directory is created.
	if _, err := os.ReadDir(dir); !os.IsNotExist(err) {
		t.Errorf("a rejected document created %s: %v", dir, err)
	}
}

func TestOnlyTheAppsOwnEscapedTemplateIsAccepted(t *testing.T) {
	dir := tempDir(t)

	for _, rejected := range []string{
		"hello",
		`<html><body>no doctype</body></html>`,
		`<!doctype html><body>no html root</body>`,
	} {
		if _, err := Write(dir, rejected); !errors.Is(err, ErrNotGenerated) {
			t.Errorf("accepted a document that is not the generated template (%.40s): %v", rejected, err)
		}
	}

	// Active content is never produced by the template; the structural guard
	// rejects these tags outright (see validate_test for the per-rule matrix).
	for _, marker := range []string{
		`<script>alert(1)</script>`,
		`<SCRIPT src=x>`,
		`<iframe src=x>`,
		`<object data=x>`,
		`<embed src=x>`,
		`<img src=https://evil.example/x.png>`,
		`<meta http-equiv=refresh content=0>`,
	} {
		mutated := strings.Replace(templateDocument("tripwire"), "</main>", marker+"</main>", 1)
		if _, err := Write(dir, mutated); !errors.Is(err, ErrNotGenerated) {
			t.Errorf("active content passed the tripwire (%s): %v", marker, err)
		}
	}

	// Escaped learner text is ordinary content and must stay accepted.
	escaped := templateDocument("&lt;script&gt;alert(1)&lt;/script&gt;")
	written, err := Write(dir, escaped)
	if err != nil {
		t.Fatalf("escaped text must be accepted: %v", err)
	}
	if !isRegularFile(written.Path) {
		t.Errorf("%s is not a file", written.Path)
	}
}

func isRegularFile(path string) bool {
	info, err := os.Stat(path)
	return err == nil && info.Mode().IsRegular()
}

func TestFileNameIsContentAddressedHexAndCannotLeaveTheDirectory(t *testing.T) {
	one, two := templateDocument("一"), templateDocument("二")

	name := FileName(one)
	if !strings.HasPrefix(name, FilePrefix) || !strings.HasSuffix(name, FileSuffix) {
		t.Errorf("name = %q", name)
	}
	body := strings.TrimSuffix(strings.TrimPrefix(name, FilePrefix), FileSuffix)
	if len(body) != DigestHexLen {
		t.Errorf("digest width = %d, want %d", len(body), DigestHexLen)
	}
	if name != FileName(one) {
		t.Error("the same document must get the same name")
	}
	if name == FileName(two) {
		t.Error("different documents must get different names")
	}
	// No separator can appear: the name is a fixed prefix, hex and a fixed suffix.
	if strings.ContainsAny(name, `/\`) {
		t.Errorf("name carries a separator: %q", name)
	}

	if !IsManagedName(name) {
		t.Errorf("%q must be managed", name)
	}
	for _, rejected := range []string{
		FilePrefix + FileSuffix,
		FilePrefix + strings.Repeat("A", DigestHexLen) + FileSuffix,
		FilePrefix + strings.Repeat("a", DigestHexLen-1) + FileSuffix,
		FilePrefix + strings.Repeat("a", DigestHexLen+1) + FileSuffix,
		FilePrefix + strings.Repeat("a", DigestHexLen) + FileSuffix + ".tmp",
		"../" + FilePrefix + strings.Repeat("a", DigestHexLen) + FileSuffix,
		"other.html",
	} {
		if IsManagedName(rejected) {
			t.Errorf("unexpectedly treated as managed: %q", rejected)
		}
	}
}

func TestWritingIsIdempotentAndRepairsATruncatedPreviousFile(t *testing.T) {
	dir := tempDir(t)
	html := templateDocument("重复点击")

	first, err := Write(dir, html)
	if err != nil {
		t.Fatalf("first write: %v", err)
	}
	stored, err := os.ReadFile(first.Path)
	if err != nil {
		t.Fatalf("stored document: %v", err)
	}
	if first.Bytes != len(stored) {
		t.Errorf("reported %d bytes, file has %d", first.Bytes, len(stored))
	}
	if info, err := os.Stat(first.Path); err != nil || info.Size() != int64(first.Bytes) {
		t.Errorf("file size does not match the report: %v", err)
	}
	if filepath.Dir(first.Path) != dir {
		t.Errorf("artifact is in %s, want %s", filepath.Dir(first.Path), dir)
	}
	original, err := os.Stat(first.Path)
	if err != nil {
		t.Fatal(err)
	}

	time.Sleep(20 * time.Millisecond)
	second, err := Write(dir, html)
	if err != nil {
		t.Fatalf("repeat write: %v", err)
	}
	if first.FileName != second.FileName {
		t.Errorf("repeat write changed the name: %q vs %q", first.FileName, second.FileName)
	}
	again, err := os.Stat(second.Path)
	if err != nil {
		t.Fatal(err)
	}
	if !again.ModTime().Equal(original.ModTime()) {
		t.Error("identical content must not be rewritten on a repeat click")
	}
	if names := dirNames(t, dir); len(names) != 1 || names[0] != first.FileName {
		t.Errorf("directory holds %v, want [%s]", names, first.FileName)
	}

	// A half-written file from a crashed run must not be served as a preview.
	if err := os.WriteFile(second.Path, []byte("truncated"), 0o644); err != nil {
		t.Fatal(err)
	}
	repaired, err := Write(dir, html)
	if err != nil {
		t.Fatalf("repair write: %v", err)
	}
	fixed, err := os.ReadFile(repaired.Path)
	if err != nil {
		t.Fatal(err)
	}
	if string(fixed) != string(stored) {
		t.Error("a truncated artifact was not repaired")
	}
}

func TestRetentionIsBoundedAndNeverTouchesUnmanagedEntries(t *testing.T) {
	dir := tempDir(t)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}

	unrelated := filepath.Join(dir, "notes.txt")
	if err := os.WriteFile(unrelated, []byte("keep me"), 0o644); err != nil {
		t.Fatal(err)
	}
	unrelatedDir := filepath.Join(dir, "nested")
	if err := os.MkdirAll(unrelatedDir, 0o755); err != nil {
		t.Fatal(err)
	}

	names := make([]string, 0, MaxRetainedArtifacts+4)
	for i := 0; i < MaxRetainedArtifacts+4; i++ {
		written, err := Write(dir, templateDocument(string(rune('a'+i))))
		if err != nil {
			t.Fatalf("write preview %d: %v", i, err)
		}
		names = append(names, written.FileName)
		// Keep the ordering deterministic: retention sorts by mtime.
		time.Sleep(5 * time.Millisecond)
	}

	managed := make([]string, 0, len(names))
	for _, name := range dirNames(t, dir) {
		if IsManagedName(name) {
			managed = append(managed, name)
		}
	}
	if len(managed) != MaxRetainedArtifacts {
		t.Errorf("retained %d managed files, want %d", len(managed), MaxRetainedArtifacts)
	}
	// The newest document survives, the oldest ones are gone.
	if !containsString(managed, names[len(names)-1]) {
		t.Error("the newest artifact was pruned")
	}
	if containsString(managed, names[0]) {
		t.Error("the oldest artifact survived the retention policy")
	}
	if !isRegularFile(unrelated) {
		t.Error("an unrelated file was removed")
	}
	if info, err := os.Stat(unrelatedDir); err != nil || !info.IsDir() {
		t.Error("an unrelated directory was removed")
	}
}

func containsString(list []string, want string) bool {
	for _, item := range list {
		if item == want {
			return true
		}
	}
	return false
}

func TestStagingLeftoversAreKeptWhileYoungAndPrunedOnceStale(t *testing.T) {
	dir := tempDir(t)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}

	// A staging file belonging to another in-flight document: the write below must
	// neither consume nor delete it.
	other := FileName(templateDocument("in flight"))
	young := filepath.Join(dir, "."+other+"."+strconv.Itoa(os.Getpid())+"-7.tmp")
	if err := os.WriteFile(young, []byte("half"), 0o644); err != nil {
		t.Fatal(err)
	}

	if _, err := Write(dir, templateDocument("staging")); err != nil {
		t.Fatalf("write preview: %v", err)
	}
	if !isRegularFile(young) {
		t.Error("a young staging file must be left alone")
	}

	stale := time.Now().Add(-time.Hour)
	if err := os.Chtimes(young, stale, stale); err != nil {
		t.Fatal(err)
	}

	if _, err := Write(dir, templateDocument("staging-2")); err != nil {
		t.Fatalf("write second: %v", err)
	}
	if isRegularFile(young) {
		t.Error("a stale staging file must be pruned")
	}
}

func TestOpenTargetMustBeTheManagedFileInsideThePreviewDirectory(t *testing.T) {
	parent := t.TempDir()
	dir := filepath.Join(parent, "cache")
	written, err := Write(dir, templateDocument("target"))
	if err != nil {
		t.Fatalf("write preview: %v", err)
	}
	if err := EnsureOpenTarget(dir, written.Path); err != nil {
		t.Fatalf("managed target rejected: %v", err)
	}

	// A file in the same directory with an unmanaged name is not a preview.
	foreign := filepath.Join(dir, "evil.html")
	if err := os.WriteFile(foreign, []byte("<script>"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := EnsureOpenTarget(dir, foreign); !errors.Is(err, ErrUnavailable) {
		t.Errorf("unmanaged name = %v, want %v", err, ErrUnavailable)
	}

	// Neither is a managed-looking name outside the preview directory.
	outside := filepath.Join(parent, written.FileName)
	if err := os.WriteFile(outside, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := EnsureOpenTarget(dir, outside); !errors.Is(err, ErrUnavailable) {
		t.Errorf("target outside the directory = %v, want %v", err, ErrUnavailable)
	}

	// Nor is a managed name that points somewhere else through a symlink.
	link := filepath.Join(dir, FilePrefix+strings.Repeat("b", DigestHexLen)+FileSuffix)
	if err := os.Symlink(outside, link); err != nil {
		t.Skipf("this platform cannot make a symlink: %v", err)
	}
	if err := EnsureOpenTarget(dir, link); !errors.Is(err, ErrUnavailable) {
		t.Errorf("symlink escaping the directory = %v, want %v", err, ErrUnavailable)
	}
}

func TestErrorCodesAndMessagesStayBoundedAndPathFree(t *testing.T) {
	for _, failure := range []*Error{ErrEmpty, ErrTooLarge, ErrNotGenerated, ErrUnavailable} {
		code := string(failure.Code)
		if !strings.HasPrefix(code, "EXPLAINER_") {
			t.Errorf("unexpected code %q", code)
		}
		for _, r := range code {
			if r < 'A' || r > 'Z' {
				if r != '_' {
					t.Errorf("code %q is not a stable identifier", code)
				}
			}
		}
		if strings.TrimSpace(failure.Message) == "" {
			t.Errorf("%s has no message", code)
		}
		if len(failure.Message) >= 160 {
			t.Errorf("%s message is %d bytes, want under 160", code, len(failure.Message))
		}
		if strings.ContainsAny(failure.Message, `/\`) {
			t.Errorf("%s message leaks a path: %q", code, failure.Message)
		}
		if !strings.HasPrefix(failure.Error(), code+": ") {
			t.Errorf("%s renders %q", code, failure.Error())
		}
	}

	codes := make(map[Code]bool, 4)
	for _, failure := range []*Error{ErrEmpty, ErrTooLarge, ErrNotGenerated, ErrUnavailable} {
		if codes[failure.Code] {
			t.Errorf("duplicate code %q", failure.Code)
		}
		codes[failure.Code] = true
	}
	if len(codes) != 4 {
		t.Errorf("%d distinct codes, want 4", len(codes))
	}
}

// The stored document, as the browser will load it.
func storedDocument(t *testing.T, dir, html string) (Artifact, string) {
	t.Helper()
	written, err := Write(dir, html)
	if err != nil {
		t.Fatalf("write preview: %v", err)
	}
	document, err := os.ReadFile(written.Path)
	if err != nil {
		t.Fatalf("read stored document: %v", err)
	}
	return written, string(document)
}

func TestStoredDocumentStartsWithTheShellCSPMeta(t *testing.T) {
	dir := tempDir(t)
	written, document := storedDocument(t, dir, templateDocument("csp"))

	// Exactly one policy, produced by the shell: the renderer cannot add one
	// (`http-equiv` is not in the attribute table, see validate_test).
	if count := strings.Count(strings.ToLower(document), "content-security-policy"); count != 1 {
		t.Errorf("stored document carries %d CSP metas, want 1", count)
	}
	head, ok := headOpenEnd(document)
	if !ok {
		t.Fatal("stored document has no head start tag")
	}
	firstChild := strings.TrimLeft(document[head:], " \t\r\n")
	want := "<" + CSPMetaTag + ` content="` + CSP + `" />`
	if !strings.HasPrefix(firstChild, want) {
		t.Errorf("CSP meta must be the first element in <head>: %.120s", firstChild)
	}

	// Directives the preview relies on: nothing loads, only the inline stylesheet
	// is permitted, and forms/base-URI tricks are closed.
	for _, directive := range []string{
		"default-src 'none'",
		"style-src 'unsafe-inline'",
		"form-action 'none'",
		"base-uri 'none'",
	} {
		if !strings.Contains(CSP, directive) {
			t.Errorf("CSP lost %s", directive)
		}
		if !strings.Contains(document, directive) {
			t.Errorf("stored document lost %s", directive)
		}
	}
	if strings.Contains(CSP, "script-src") {
		t.Error("scripts must fall back to default-src")
	}
	if strings.Contains(CSP, "*") {
		t.Error("wildcard source in the preview policy")
	}
	if strings.Contains(CSP, "http") || strings.Contains(CSP, "unsafe-eval") {
		t.Error("remote/eval source in the preview policy")
	}

	// The content-addressed file name matches the bytes on disk.
	if got := filepath.Base(written.Path); got != FileName(document) {
		t.Errorf("file name %q does not address the stored bytes", got)
	}
	if written.Bytes != len(document) {
		t.Errorf("reported %d bytes, stored %d", written.Bytes, len(document))
	}
}

func TestTheRendererDocumentIsValidatedBeforeTheCSPIsInjected(t *testing.T) {
	dir := tempDir(t)

	// A renderer-supplied policy is still rejected: injection happens exactly once,
	// from the shell.
	spoofed := strings.Replace(templateDocument("spoof"), "</head>",
		`<meta http-equiv="Content-Security-Policy" content="default-src *" /></head>`, 1)
	if _, err := Write(dir, spoofed); !errors.Is(err, ErrNotGenerated) {
		t.Errorf("a renderer-supplied policy = %v, want %v", err, ErrNotGenerated)
	}

	// A document without <head> has nowhere to put the policy: reject it rather
	// than writing an unprotected file.
	if _, err := Write(dir, `<!doctype html><html lang="zh-CN"><body><p>x</p></body></html>`); !errors.Is(err, ErrNotGenerated) {
		t.Errorf("a document without a head = %v, want %v", err, ErrNotGenerated)
	}
	if entries, err := os.ReadDir(dir); err == nil && len(entries) != 0 {
		t.Errorf("a rejected document wrote %v", entries)
	}
}

func TestWriteReportsAnUnwritableDirectoryAsUnavailable(t *testing.T) {
	// A regular file where the preview directory belongs.
	blocked := filepath.Join(t.TempDir(), "blocked")
	if err := os.WriteFile(blocked, []byte("not a directory"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := Write(filepath.Join(blocked, DirName), templateDocument("x")); !errors.Is(err, ErrUnavailable) {
		t.Errorf("unwritable directory = %v, want %v", err, ErrUnavailable)
	}
}

// TestRewritingAnEvictedArtifactKeepsTheDirectoryBounded pins the retention
// budget against a repeated open of an old document: its content is unchanged, so
// the file is not rewritten, its mtime stays old, and counting it on top of the
// newest MaxRetainedArtifacts left one file too many.
func TestRewritingAnEvictedArtifactKeepsTheDirectoryBounded(t *testing.T) {
	dir := tempDir(t)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}

	oldest := templateDocument("evicted")
	if _, err := Write(dir, oldest); err != nil {
		t.Fatalf("write the document that will be evicted: %v", err)
	}
	time.Sleep(5 * time.Millisecond)
	for i := 0; i < MaxRetainedArtifacts; i++ {
		if _, err := Write(dir, templateDocument(string(rune('m'+i)))); err != nil {
			t.Fatalf("write preview %d: %v", i, err)
		}
		time.Sleep(5 * time.Millisecond)
	}

	// The old document is opened again: same content, so nothing is rewritten.
	reopened, err := Write(dir, oldest)
	if err != nil {
		t.Fatalf("reopen the evicted document: %v", err)
	}
	if !isRegularFile(reopened.Path) {
		t.Fatal("the reopened artifact is not on disk")
	}

	managed := make([]string, 0, MaxRetainedArtifacts+1)
	for _, name := range dirNames(t, dir) {
		if IsManagedName(name) {
			managed = append(managed, name)
		}
	}
	if len(managed) > MaxRetainedArtifacts {
		t.Fatalf("retained %d managed files after reopening an evicted one, want at most %d",
			len(managed), MaxRetainedArtifacts)
	}
	if !containsString(managed, reopened.FileName) {
		t.Error("the artifact the caller just opened was pruned")
	}
}
