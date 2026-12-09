package main

import (
	"context"
	"errors"
	"path/filepath"

	"github.com/egoist/mygo"

	"github.com/RedpoQ/zhifan/desktop/internal/diag"
	"github.com/RedpoQ/zhifan/desktop/internal/preview"
)

// The diagnostic and preview abilities. Each keeps the signature of its Tauri
// command (`frontend/src/lib/desktop-api.ts`) and delegates to the package that
// owns the behaviour: `internal/diag` for the bounded log lifecycle
// (`docs/MYGO_HOST_CONTRACT.md` §3.1 A13/A14, §3.2 B8) and `internal/preview` for
// the content-addressed hand-off (§3.1 A12, §3.2 B9, §3.3 C3).
//
// What is left here is what a binding is for: resolving the platform directory,
// mapping the wire types, and turning a package failure into the failure shape
// §5.4 fixes for that command.
//
// Owner: the M4 implementer. Do not edit from another milestone.

// GetDiagnosticLogInfo reports where the persisted diagnostic log lives and how
// much of the budget it uses.
//
// The directory is `App.Path(PathLogs)`, resolved on every call: the settings page
// reads it to show a real absolute path, and a cached one would be a claim about a
// machine the caller is not on.
func (DesktopService) GetDiagnosticLogInfo(ctx context.Context) (DiagnosticLogInfo, error) {
	dir, err := diagnosticLogDir()
	if err != nil {
		return DiagnosticLogInfo{}, err
	}
	inventory := diag.ReadInventory(dir)
	files := make([]DiagnosticLogFile, 0, len(inventory.Files))
	for _, file := range inventory.Files {
		files = append(files, DiagnosticLogFile{Name: file.Name, Bytes: int(file.Bytes)})
	}
	return DiagnosticLogInfo{
		Directory:       dir,
		FileName:        diag.LogFileName,
		MaxFileBytes:    int(diag.MaxFileBytes),
		MaxRotatedFiles: diag.MaxRotatedFiles,
		MaxTotalBytes:   int(diag.MaxTotalBytes),
		Files:           files,
		TotalBytes:      int(inventory.TotalBytes),
	}, nil
}

// ClearDiagnosticLogs removes this app's diagnostic log files and answers how many
// went.
//
// Only names `diag` writes are candidates, so a file the user dropped in the
// directory survives (A14). Its failure is a message, as `desktop-api.ts` reads it.
func (DesktopService) ClearDiagnosticLogs(ctx context.Context) (int, error) {
	dir, err := diagnosticLogDir()
	if err != nil {
		return 0, err
	}
	removed, err := diag.Clear(dir)
	if err != nil {
		return 0, errors.New("清除诊断日志失败")
	}
	return removed, nil
}

// OpenGeneratedHtmlPreview writes one generated HTML document to the app cache and
// opens it in the default browser.
//
// The caller supplies the document text and nothing else. Validation, the
// content-addressed name, the CSP the shell injects, the retention policy and the
// second check before the OS is asked all live in `internal/preview`; a failure
// keeps the closed code set of `GeneratedHtmlPreviewErrorCode` in
// `desktop-api.ts`, because the page branches on that union.
func (DesktopService) OpenGeneratedHtmlPreview(ctx context.Context, html string) (GeneratedHtmlPreview, error) {
	if !preview.IsOpenable() {
		// No handler on this machine: report the preview's own failure instead of
		// writing 4 MiB the OS was never going to open.
		return GeneratedHtmlPreview{}, previewFailure(preview.ErrUnavailable)
	}
	dir, err := explainerPreviewDir()
	if err != nil {
		return GeneratedHtmlPreview{}, previewFailure(err)
	}
	artifact, err := preview.Write(dir, html)
	if err != nil {
		return GeneratedHtmlPreview{}, previewFailure(err)
	}
	if err := preview.OpenInDefaultBrowser(dir, artifact.Path); err != nil {
		return GeneratedHtmlPreview{}, previewFailure(err)
	}
	return GeneratedHtmlPreview{FileName: artifact.FileName, Bytes: artifact.Bytes}, nil
}

// diagnosticLogDir is the application log directory the platform resolves.
func diagnosticLogDir() (string, error) {
	dir, err := mygo.App.Path(mygo.PathLogs)
	if err != nil {
		// The Tauri command rejected with this text; `desktop-api.ts` shows a message
		// for this command, so it stays a sentence, not a code.
		return "", errors.New("无法解析应用日志目录")
	}
	return dir, nil
}

// explainerPreviewDir is the app cache sub-directory previews are stored in.
func explainerPreviewDir() (string, error) {
	cache, err := mygo.App.Path(mygo.PathCache)
	if err != nil {
		return "", preview.ErrUnavailable
	}
	return filepath.Join(cache, preview.DirName), nil
}

// previewFailure turns a preview failure into the structured `{code, message}` the
// page parses out of the rejection text (`errors.go`, and the splitter in
// `frontend/src/lib/desktop-client/index.ts`).
func previewFailure(err error) error {
	var failure *preview.Error
	if errors.As(err, &failure) {
		return failuref(string(failure.Code), "%s", failure.Message)
	}
	return failuref(string(preview.ErrUnavailable.Code), "%s", preview.ErrUnavailable.Message)
}
