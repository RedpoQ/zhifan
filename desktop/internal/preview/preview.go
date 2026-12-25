// Package preview stores one generated explainer document and hands it to the
// system's default handler.
//
// ## Why this package exists
//
// 「学习线程图解」的导出 HTML 是前端模板的确定性输出:
// `buildStudyThreadExplainerHtml` writes the whole document as one template, every
// interpolated field has already gone through `escapeHtml`, and the template
// carries no `<script>` and no remote resource. The desktop shell has to show it
// in the user's browser, but it **must not** expose "open any path / any URL /
// any shell command" to the renderer: that is the boundary that reaches arbitrary
// local programs and system protocol handlers, so an injected renderer would gain
// persistent execution.
//
// Three things hold at once:
//
//   - **The caller supplies only the HTML text.** The command has no path, no URL
//     and no file name, and the file name is derived from the document's content
//     (`zhifan-explainer-<first 32 hex of sha256>.html`), so the target cannot be
//     chosen by the caller nor escaped with `..` or an absolute path.
//   - **The location is the app's.** Only `<cache>/explainer-preview`: not the
//     user's documents, not the business data root, not the executable's
//     directory, and nothing that survives as a fact needing migration.
//   - **It is bounded.** 4 MiB per document, at most 8 managed files, and only
//     names this package writes are ever deleted.
//
// The document's tags, attributes, styles and entities are checked by the static
// allow-list in `validate.go` (see there for why a keyword blacklist is not a
// boundary). The shell then injects its own CSP meta, because the artifact is
// opened by the real browser over `file://`, where the app web view's CSP does not
// apply.
//
// The hand-off happens only after a second check ([EnsureOpenTarget]): target and
// directory are canonicalized, and the target must be a managed name directly
// inside the directory — a symlink or a hand-placed file in the cache is never
// handed to the OS.
//
// ## Contract
//
// `docs/MYGO_HOST_CONTRACT.md` §3.1 A12 / §3.2 B9 / §3.3 C3, and
// `docs/EXPLAINER_HTML_EXPORT.md`. The renderer-facing codes are the four
// `GeneratedHtmlPreviewErrorCode` values `frontend/src/lib/desktop-api.ts`
// already types; a code here is never invented.
package preview

import (
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

// The artifact layout. The names are the ones the Tauri shell wrote, so a cache
// directory carried over from an older build stays readable and prunable.
const (
	// DirName is the cache sub-directory this package owns
	// (`<App.Path(PathCache)>/explainer-preview`).
	DirName = "explainer-preview"
	// FilePrefix starts every managed file name.
	FilePrefix = "zhifan-explainer-"
	// FileSuffix ends every managed file name.
	FileSuffix = ".html"
	// DigestHexLen is the hex width of the content digest in a file name
	// (128 bits).
	DigestHexLen = 32
	// MaxArtifactBytes is the hard cap for one generated document.
	MaxArtifactBytes = 4 * 1024 * 1024
	// MaxRetainedArtifacts is how many managed files are kept; older previews are
	// pruned after each write.
	MaxRetainedArtifacts = 8
	// StagingGrace is how long a staged write may belong to a concurrent
	// invocation and is therefore left alone by the prune.
	StagingGrace = 10 * time.Minute
)

// The content policy the shell injects, never the renderer.
//
// The artifact is opened by the **user's real browser** over `file://`, where the
// app web view's CSP does not apply, and structural validation alone cannot stop
// a resource reference (CSS `image-set("https://…" 1x)`, a `src:` descriptor, a
// future attribute). This meta is the boundary that actually blocks the request
// and any script: everything falls back to `default-src 'none'`, and only the
// template's inline `<style>` block is allowed.
const (
	// CSP is the injected policy.
	CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
	// CSPMetaTag is the injected element; it is the first child of `<head>` by
	// construction.
	CSPMetaTag = `meta http-equiv="Content-Security-Policy"`
)

// Code is a stable failure code of the renderer-facing hand-off.
type Code string

// The four codes `desktop-api.ts` types as `GeneratedHtmlPreviewErrorCode`.
const (
	// CodeEmpty: the renderer sent an empty document.
	CodeEmpty Code = "EXPLAINER_HTML_EMPTY"
	// CodeTooLarge: the document exceeds [MaxArtifactBytes].
	CodeTooLarge Code = "EXPLAINER_HTML_TOO_LARGE"
	// CodeNotGenerated: the document is not the app's own escaped template output.
	CodeNotGenerated Code = "EXPLAINER_HTML_NOT_GENERATED"
	// CodeUnavailable: the cache directory or the default handler is unavailable.
	CodeUnavailable Code = "EXPLAINER_PREVIEW_UNAVAILABLE"
)

// Error is a preview failure: a stable code and a bounded, path-free message.
//
// The message never contains a path, a URL or a raw filesystem error, because the
// page shows it as-is.
type Error struct {
	// Code is one of the four renderer-facing codes.
	Code Code
	// Message is user-facing text, under 160 bytes and free of separators.
	Message string
}

func (e *Error) Error() string { return string(e.Code) + ": " + e.Message }

// The failures a caller can compare against with errors.Is.
var (
	// ErrEmpty is returned for an empty document.
	ErrEmpty = &Error{Code: CodeEmpty, Message: "生成的图解 HTML 是空的，没有可预览的内容。"}
	// ErrTooLarge is returned for a document over [MaxArtifactBytes].
	ErrTooLarge = &Error{
		Code:    CodeTooLarge,
		Message: "生成的图解 HTML 超过 " + strconv.Itoa(MaxArtifactBytes/(1024*1024)) + " MiB 上限，已停止预览。",
	}
	// ErrNotGenerated is returned for a document outside the static allow-list.
	ErrNotGenerated = &Error{Code: CodeNotGenerated, Message: "只允许预览由应用模板生成的图解 HTML。"}
	// ErrUnavailable is returned when the cache directory or the default handler
	// is unavailable, and when the target fails the hand-off check.
	ErrUnavailable = &Error{Code: CodeUnavailable, Message: "无法在默认浏览器中打开图解预览。"}
)

// Artifact is one stored document.
type Artifact struct {
	// FileName is the managed, content-addressed name; never caller-supplied.
	FileName string
	// Path is the absolute path inside the preview directory.
	Path string
	// Bytes is the stored document's size, CSP meta included.
	Bytes int
}

// FileName is the content-addressed name for one stored document.
func FileName(document string) string {
	return FilePrefix + digest(document) + FileSuffix
}

// digest is the first [DigestHexLen] hex characters of the document's SHA-256.
func digest(document string) string {
	sum := sha256.Sum256([]byte(document))
	return hex.EncodeToString(sum[:])[:DigestHexLen]
}

// IsManagedName reports whether name is a file this package owns: the prefix, 32
// lowercase hex characters and the suffix.
//
// No separator can appear, because the name is a fixed prefix, hex and a fixed
// suffix only, which is what makes a traversal impossible by construction.
func IsManagedName(name string) bool {
	rest, ok := strings.CutPrefix(name, FilePrefix)
	if !ok {
		return false
	}
	body, ok := strings.CutSuffix(rest, FileSuffix)
	if !ok || len(body) != DigestHexLen {
		return false
	}
	for i := 0; i < len(body); i++ {
		c := body[i]
		if c >= '0' && c <= '9' || c >= 'a' && c <= 'f' {
			continue
		}
		return false
	}
	return true
}

// isStagingName reports whether name is a staging file this package owns:
// `.<managed>.<pid>-<seq>.tmp`.
func isStagingName(name string) bool {
	rest, ok := strings.CutPrefix(name, ".")
	if !ok {
		return false
	}
	rest, ok = strings.CutSuffix(rest, ".tmp")
	if !ok {
		return false
	}
	// The stamp follows the *last* dot: a managed name itself contains one
	// (`zhifan-explainer-<hex>.html`), so the split has to come from the right.
	split := strings.LastIndexByte(rest, '.')
	if split < 0 {
		return false
	}
	managed, stamp := rest[:split], rest[split+1:]
	if !IsManagedName(managed) || stamp == "" {
		return false
	}
	for i := 0; i < len(stamp); i++ {
		c := stamp[i]
		if c >= '0' && c <= '9' || c == '-' {
			continue
		}
		return false
	}
	return true
}

// stagingSeq keeps two concurrent invocations writing identical content apart, so
// neither ever stages over the other's temp file.
var stagingSeq atomic.Uint64

func stagingName(fileName string) string {
	return "." + fileName + "." + strconv.Itoa(os.Getpid()) + "-" +
		strconv.FormatUint(stagingSeq.Add(1), 10) + ".tmp"
}

// withCSP inserts the fixed CSP meta as the first child of `<head>`.
//
// The renderer cannot produce `http-equiv` (the attribute table has no such
// entry), so the stored document contains exactly this one policy.
func withCSP(html string) (string, bool) {
	insertAt, ok := headOpenEnd(html)
	if !ok {
		return "", false
	}
	var b strings.Builder
	b.Grow(len(html) + len(CSP) + 64)
	b.WriteString(html[:insertAt])
	b.WriteString("\n  <")
	b.WriteString(CSPMetaTag)
	b.WriteString(` content="`)
	b.WriteString(CSP)
	b.WriteString(`" />`)
	b.WriteString(html[insertAt:])
	return b.String(), true
}

// Write validates one preview into dir and returns what it stored.
//
// Order matches the repository's cross-resource rule: validate, stage under a
// private temp name, rename into place atomically, then prune. A file whose
// content-addressed name is already present with the same length is not rewritten
// (a repeated click is idempotent); a truncated leftover is repaired.
//
// What reaches the disk is [withCSP] of the validated input, and the name is
// derived from **that** document, so the name always matches the bytes on disk.
func Write(dir, html string) (Artifact, error) {
	if html == "" {
		return Artifact{}, ErrEmpty
	}
	if len(html) > MaxArtifactBytes {
		return Artifact{}, ErrTooLarge
	}
	if violation := validate(html); violation != nil {
		return Artifact{}, ErrNotGenerated
	}

	document, ok := withCSP(html)
	if !ok {
		return Artifact{}, ErrNotGenerated
	}
	size := len(document)
	if size > MaxArtifactBytes {
		return Artifact{}, ErrTooLarge
	}

	if err := os.MkdirAll(dir, 0o755); err != nil {
		return Artifact{}, ErrUnavailable
	}

	name := FileName(document)
	if !IsManagedName(name) {
		// Unreachable by construction; kept so a future change to the name cannot
		// silently hand an unmanaged path to the OS.
		return Artifact{}, ErrUnavailable
	}
	path := filepath.Join(dir, name)

	if info, err := os.Stat(path); err != nil || !info.Mode().IsRegular() || info.Size() != int64(size) {
		staging := filepath.Join(dir, stagingName(name))
		if err := stage(staging, path, document); err != nil {
			return Artifact{}, ErrUnavailable
		}
	}

	prune(dir, name)
	return Artifact{FileName: name, Path: path, Bytes: size}, nil
}

// stage writes document to staging and renames it onto path.
func stage(staging, path, document string) error {
	if err := os.WriteFile(staging, []byte(document), 0o644); err != nil {
		_ = os.Remove(staging)
		return err
	}
	if err := os.Rename(staging, path); err != nil {
		_ = os.Remove(staging)
		return err
	}
	return nil
}

// EnsureOpenTarget is the second check before the OS is asked to open anything:
// the target must still be a managed file directly inside dir, symlinks resolved.
func EnsureOpenTarget(dir, path string) error {
	name := filepath.Base(path)
	if !IsManagedName(name) {
		return ErrUnavailable
	}
	canonicalDir, err := filepath.EvalSymlinks(dir)
	if err != nil {
		return ErrUnavailable
	}
	canonicalPath, err := filepath.EvalSymlinks(path)
	if err != nil {
		return ErrUnavailable
	}
	if filepath.Dir(canonicalPath) != canonicalDir {
		return ErrUnavailable
	}
	if filepath.Base(canonicalPath) != name {
		return ErrUnavailable
	}
	return nil
}

// keptArtifact is one managed file as the prune sees it.
type keptArtifact struct {
	name     string
	modified time.Time
}

// prune keeps at most [MaxRetainedArtifacts] managed files, newest first.
//
// Best-effort: an unreadable entry or a failed removal never fails the preview.
// Only [IsManagedName] entries are candidates, so unrelated files and directories
// in the cache are never touched.
func prune(dir, keep string) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return
	}
	now := time.Now()
	managed := make([]keptArtifact, 0, len(entries))
	staging := make([]keptArtifact, 0, len(entries))
	for _, entry := range entries {
		info, err := entry.Info()
		if err != nil || !info.Mode().IsRegular() {
			continue
		}
		name := entry.Name()
		switch {
		case IsManagedName(name):
			managed = append(managed, keptArtifact{name: name, modified: info.ModTime()})
		case isStagingName(name):
			staging = append(staging, keptArtifact{name: name, modified: info.ModTime()})
		}
	}

	// Newest first; the name breaks ties deterministically.
	sort.Slice(managed, func(i, j int) bool {
		if !managed[i].modified.Equal(managed[j].modified) {
			return managed[i].modified.After(managed[j].modified)
		}
		return managed[i].name > managed[j].name
	})
	// The artifact being kept occupies one of the budget's slots, even when its
	// content is old and the file itself was not rewritten (a repeated open of an
	// already-evicted document). Counting it on top of the budget is how the
	// directory reached MaxRetainedArtifacts+1 files.
	budget := MaxRetainedArtifacts
	for _, artifact := range managed {
		if artifact.name == keep {
			budget--
			break
		}
	}
	kept := 0
	for _, artifact := range managed {
		if artifact.name == keep {
			continue
		}
		if kept < budget {
			kept++
			continue
		}
		_ = os.Remove(filepath.Join(dir, artifact.name))
	}

	// Orphaned staging files from a crashed run. Anything young enough to belong
	// to a concurrent invocation is left alone.
	for _, leftover := range staging {
		if now.Sub(leftover.modified) > StagingGrace {
			_ = os.Remove(filepath.Join(dir, leftover.name))
		}
	}
}

// IsOpenable reports whether this process can hand a file to the OS: the platform
// opener is on the PATH.
//
// It lets a caller answer "can this build preview?" without trying to open
// something.
func IsOpenable() bool { return openerAvailable() }
