//go:build windows

package host_test

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/egoist/mygo"

	"github.com/RedpoQ/zhifan/desktop/internal/diag"
	"github.com/RedpoQ/zhifan/desktop/internal/host"
	"github.com/RedpoQ/zhifan/desktop/internal/preview"
)

// The real-window half of the preview isolation check.
//
// The unit checks pin the trust level the preview window is created with; this one
// shows the web engine honouring it: one bound Go method, called from two pages of
// the same window shape — a trusted `about:blank` page and an untrusted preview
// page — resolves in the first and is refused in the second.
//
// It needs a desktop session (WebView2), so it runs only when asked:
//
//	GOOS=windows GOARCH=amd64 go test -c -o build/host-probe.exe ./internal/host
//	ZHIFAN_DESKTOP_WINDOW_TEST=1 ./build/host-probe.exe
//
// The env gate is what keeps `go test ./...` on a build machine from opening a
// window: without it the file behaves as if it were not there.
const probeGate = "ZHIFAN_DESKTOP_WINDOW_TEST"

// probeService is the bound service the two pages try to reach. It answers, so a
// refusal is the engine's decision and not the method's.
type probeService struct{}

// Echo answers with the text it was given.
func (probeService) Echo(_ context.Context, text string) (string, error) {
	return "echo " + text, nil
}

func TestMain(m *testing.M) {
	if os.Getenv(probeGate) != "1" {
		os.Exit(m.Run())
	}
	os.Exit(runWindowProbe())
}

// runWindowProbe opens the two windows, prints what it measured and answers with
// the process exit code. It runs on the main goroutine, which `App.Run` requires.
func runWindowProbe() int {
	stage, err := os.MkdirTemp("", "zhifan-host-probe-")
	if err != nil {
		fmt.Printf("probe: %v\n", err)
		return 1
	}
	defer os.RemoveAll(stage)

	mygo.App.SetName("zhifan-desktop-host-probe")
	mygo.App.SetVersion("0.2.0-alpha.1")
	mygo.BindAs("Probe", probeService{})

	sink := diag.NewSink(filepath.Join(stage, "logs"))
	if err := diag.Init(sink.Dir()); err != nil {
		fmt.Printf("diag_init=failed %v\n", err)
		return 1
	}

	// "process.start -> window visible" (`docs/DIAGNOSTIC_LOGS.md` §7.1) starts when
	// the app starts, so the probe times from here: everything before this line is
	// the Go runtime and the package's own initialization.
	probeStart := time.Now()

	facts := make(chan string, 32)
	failures := make(chan int, 1)

	mygo.App.WhenReady(func() {
		// The session drives the pages from its own goroutine: a page evaluation
		// waits for the main thread, so it must not run on it.
		go func() {
			failures <- runSession(sink, filepath.Join(stage, "cache"), probeStart, func(format string, args ...any) {
				facts <- fmt.Sprintf(format, args...)
			})
			mygo.App.Quit()
		}()
	})

	runErr := mygo.App.Run()
	close(facts)
	for fact := range facts {
		fmt.Println(fact)
	}

	failed := 0
	select {
	case failed = <-failures:
	default:
		failed = 1
		fmt.Println("session=did-not-finish")
	}
	if runErr != nil {
		fmt.Printf("event_loop=%v\n", runErr)
		failed = 1
	}
	fmt.Printf("host_exit=%d\n", failed)
	return failed
}

// runSession is the whole check and answers how many expectations failed.
func runSession(sink *diag.Sink, cacheDir string, started time.Time, report func(string, ...any)) int {
	failed := 0
	expect := func(ok bool, format string, args ...any) {
		label := fmt.Sprintf(format, args...)
		if ok {
			report("PASS %s", label)
			return
		}
		report("FAIL %s", label)
		failed++
	}

	// 1. The release window: created from the host's options, revealed once.
	main := host.MainWindow{Title: "知返 · 窗口探针", URL: "about:blank"}
	window, err := main.Open()
	if err != nil {
		report("FAIL main window: %v", err)
		return failed + 1
	}
	defer window.Destroy()

	ready := make(chan struct{})
	var once sync.Once
	window.OnReadyToShow(func() { once.Do(func() { close(ready) }) })

	if err := host.Reveal(window, sink); err != nil {
		report("FAIL reveal: %v", err)
		failed++
	}
	expect(window.IsVisible(), "window visible %d ms after the app started", time.Since(started).Milliseconds())
	expect(waitReady(ready, 15*time.Second), "window reported ready-to-show")

	// 2. A trusted page may call a bound Go method: the contrast that makes the
	//    refusal below the engine's answer about *this page*, not about the method.
	expect(waitPageReady(window, 15*time.Second), "trusted page finished loading")
	expect(callOutcome(window, 10*time.Second) == "resolved:echo probe", "trusted page called the bound method")

	// 3. An untrusted preview window is the same window shape with a document in it.
	document := `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" />` +
		`<title>probe</title></head><body><main><h1>图解</h1></main></body></html>`
	view, err := host.OpenPreview(host.PreviewWindow{Title: "图解预览"}, document)
	if err != nil {
		report("FAIL preview window: %v", err)
		return failed + 1
	}
	defer view.Destroy()

	expect(waitPageReady(view, 15*time.Second), "preview page finished loading")
	outcome := callOutcome(view, 10*time.Second)
	expect(strings.HasPrefix(outcome, "rejected:"), "preview page could not call the bound method (%s)", outcome)
	expect(strings.Contains(outcome, "untrusted"), "the refusal names PageOptions.Untrusted (%s)", outcome)

	// 4. The stored document carries the shell's policy, so its own scripts cannot
	//    run even where an engine did not honour the page's trust level.
	artifact, err := preview.Write(cacheDir, document)
	if err != nil {
		report("FAIL storing the document: %v", err)
		failed++
	} else {
		stored, readErr := os.ReadFile(artifact.Path)
		expect(readErr == nil, "the stored document is readable")
		expect(strings.Contains(string(stored), preview.CSP), "the stored document carries the preview CSP")
		expect(preview.EnsureOpenTarget(cacheDir, artifact.Path) == nil, "the stored artifact passes the hand-off check")
	}

	// 5. The reveal wrote static codes and nothing else.
	written, dropped := sink.Counts()
	expect(written > 0 && dropped == 0, "the diagnostic sink wrote %d lines and dropped %d", written, dropped)
	report("diag_lines=%s", strings.Join(diagCodes(sink.Dir()), ","))
	expect(allStatic(diagCodes(sink.Dir())), "every persisted line is a static event code")

	return failed
}

// callOutcome asks a window's page to call the bound method and answers what the
// promise did.
//
// The call is kicked off from the page and its outcome is parked on `window`, then
// polled: an evaluation returns the script's own completion value, and a promise is
// not one.
func callOutcome(window *mygo.Window, timeout time.Duration) string {
	window.Page().Eval(`window.__probe = 'pending'; ` +
		`window.mygo.call('Probe.Echo', 'probe').then(` +
		`v => { window.__probe = 'resolved:' + v; }, ` +
		`e => { window.__probe = 'rejected:' + String(e && e.message ? e.message : e); }); 'started'`)

	deadline := time.Now().Add(timeout)
	for {
		value, err := mygo.EvalAs[string](window.Page(), `window.__probe`)
		if err == nil && value != "pending" && value != "" {
			return value
		}
		if time.Now().After(deadline) {
			if err != nil {
				return "no answer: " + err.Error()
			}
			return "no answer"
		}
		time.Sleep(50 * time.Millisecond)
	}
}

// waitReady waits for a window's first ready-to-show.
func waitReady(ready <-chan struct{}, timeout time.Duration) bool {
	select {
	case <-ready:
		return true
	case <-time.After(timeout):
		return false
	}
}

// waitPageReady waits for the page's document to be complete.
func waitPageReady(window *mygo.Window, timeout time.Duration) bool {
	deadline := time.Now().Add(timeout)
	for {
		state, err := mygo.EvalAs[string](window.Page(), `document.readyState`)
		if err == nil && state == "complete" {
			return true
		}
		if time.Now().After(deadline) {
			return false
		}
		time.Sleep(50 * time.Millisecond)
	}
}

// diagCodes reads the persisted lines back, timestamp and level stripped.
func diagCodes(dir string) []string {
	raw, err := os.ReadFile(filepath.Join(dir, diag.LogFileName))
	if err != nil {
		return nil
	}
	lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
	codes := make([]string, 0, len(lines))
	for _, line := range lines {
		fields := strings.Fields(line)
		if len(fields) < 3 {
			codes = append(codes, "malformed")
			continue
		}
		code := fields[2]
		if len(fields) > 3 {
			code += " " + strings.Join(fields[3:], " ")
		}
		codes = append(codes, code)
	}
	return codes
}

// allStatic reports whether every persisted line is a code and safe fields only.
func allStatic(codes []string) bool {
	if len(codes) == 0 {
		return false
	}
	for _, code := range codes {
		for _, r := range code {
			if r >= 'a' && r <= 'z' || r >= '0' && r <= '9' {
				continue
			}
			if r == '.' || r == '_' || r == ' ' || r == '=' {
				continue
			}
			return false
		}
	}
	return true
}
