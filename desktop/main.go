package main

import (
	"context"
	"errors"
	"log"
	"net/http"
	"os"
	"time"

	"github.com/RedpoQ/zhifan/desktop/internal/diag"
	"github.com/RedpoQ/zhifan/desktop/internal/host"
	"github.com/egoist/mygo"
)

// appName and appVersion identify the app at run time. `desktop/mygo.json`
// declares the same values for the packager; a change belongs in both. The
// bundle identifier is read from mygo.json alone, since nothing at run time
// needs it.
const (
	appName    = windowTitle
	appVersion = "0.2.0-alpha.1"
)

// Exit codes. The smoke script asserts on them, so they must not drift.
const (
	exitOK = 0
	// exitRuntime is an unexpected failure of the app or the event loop.
	exitRuntime = 1
	// exitUsage is a failure of the environment: a bad variable, a dev server
	// that is not running, a missing built frontend.
	exitUsage = 2
	// exitLoad is the page failing to load.
	exitLoad = 3
)

func main() {
	os.Exit(run())
}

// run starts the host and answers its exit code.
func run() int {
	log.SetFlags(0)
	// The app identity comes first: `App.Path` resolves against the configured name,
	// so a path asked for before `SetName` lands under the executable's stem
	// (`zhifan-desktop`) while every binding later reports the real name (`知返`).
	mygo.App.SetName(appName)
	mygo.App.SetVersion(appVersion)
	// The persisted diagnostic log is the support trail: a static event codes
	// file under the app's log directory. It never carries a path, a URL, a
	// header value or a raw error (contract A13/A14), so binding it first is
	// what makes every later failure shareable.
	// One owner for the directory: `GetDiagnosticLogInfo`/`ClearDiagnosticLogs`
	// report and clear exactly what Init binds here.
	if dir, pathErr := diagnosticLogDir(); pathErr == nil {
		_ = diag.Init(dir)
	}
	diag.Log(diag.ProcessStart())
	log.SetPrefix("zhifan-desktop: ")
	started := time.Now()

	cfg, err := loadConfig()
	if err != nil {
		log.Printf("%v", err)
		return exitFor(err)
	}

	// `mygo generate` builds this binary, runs it with MYGO_GENERATE set and
	// expects App.Run to write the client and return without a window, so the
	// preconditions of a window must not stop it.
	generating := os.Getenv("MYGO_GENERATE") != ""
	if cfg.mode == modeDev && !generating {
		if err := waitDevServer(cfg.devURL, 5*time.Second); err != nil {
			log.Printf("%v", err)
			return exitUsage
		}
	}

	mygo.BindAs("Desktop", &DesktopService{})

	// B6/B7: the exit chain has to be both real and observable. `OnWillQuit` runs
	// after the last window closed and before the loop stops, which is the last
	// moment the worker can be converged deliberately instead of left to the Job
	// Object the process dies under; the two events it and `OnQuit` emit are the
	// support trail's end (`window.close_requested` comes from the window itself).
	mygo.App.OnWillQuit(func(*mygo.QuitEvent) {
		diag.Log(diag.AppExitRequested())
		if _, err := manager.Stop(context.Background()); err != nil {
			log.Printf("backend stop on exit: %v", err)
		}
	})
	mygo.App.OnQuit(func() { diag.Log(diag.ProcessExit()) })

	var sess *session
	mygo.App.WhenReady(func() {
		sess = openWindow(cfg, started)
	})
	if runErr := mygo.App.Run(); runErr != nil && !generating {
		log.Printf("event loop: %v", runErr)
		return exitRuntime
	}
	if sess != nil && sess.failure != nil {
		log.Printf("page load failed: %s (%d: %s)",
			sess.failure.URL, sess.failure.Code, sess.failure.Description)
		return exitLoad
	}
	return exitOK
}

// exitFor maps a failure to its exit code.
func exitFor(err error) int {
	var usage *usageError
	if errors.As(err, &usage) {
		return exitUsage
	}
	return exitRuntime
}

// waitDevServer waits for the dev server to answer, and otherwise fails with the
// command that starts it: a dev window without one is a blank window.
func waitDevServer(devURL string, timeout time.Duration) error {
	client := &http.Client{Timeout: time.Second}
	deadline := time.Now().Add(timeout)
	var last error
	for {
		// Any answer means the server is listening: a 404 on the root is still
		// the dev server, and Vite answers 200 for "/".
		resp, err := client.Get(devURL)
		if err == nil {
			resp.Body.Close()
			return nil
		}
		last = err
		if time.Now().After(deadline) {
			return usagef("dev server not reachable at %s (%v); start it with `cd frontend && npm run dev`, or set %s=release to serve %s",
				devURL, last, envMode, defaultDistDir)
		}
		time.Sleep(200 * time.Millisecond)
	}
}

// session is the window the host opened and what its page did.
type session struct {
	window  *mygo.Window
	failure *mygo.LoadError
}

// openWindow shows the app's single window on the frontend cfg names.
//
// It runs once the app is ready, on the main goroutine.
func openWindow(cfg config, started time.Time) *session {
	if cfg.mode == modeRelease && cfg.dist != "" {
		// A portable build keeps the frontend beside the executable and serves
		// it from disk over mygo://localhost/. An installed build has the same
		// files embedded by `mygo build`, so there is nothing to set up: the
		// window's URL already resolves to mygo://localhost/.
		mygo.SetFrontend(os.DirFS(cfg.dist))
		log.Printf("serving %s at mygo://localhost/", cfg.dist)
	}

	// The geometry, the pre-paint background and the remembered placement are
	// `desktop/internal/host`'s: W4 of `docs/MYGO_HOST_CONTRACT.md` keeps the
	// Tauri window's launch shape, and A? of windows.md lets MyGo restore the
	// state a `StateKey` saved, so none of the Rust monitor arithmetic returns.
	shape := host.MainWindow{
		Title:          windowTitle,
		URL:            cfg.target(),
		TrustedOrigins: cfg.trustedOrigins(),
	}
	win, openErr := shape.Open()
	if openErr != nil {
		return &session{failure: &mygo.LoadError{URL: cfg.target(), Description: openErr.Error()}}
	}
	// The window stays hidden until its first frame is ready, so no empty page
	// is painted; the reveal and its retries belong to the host package.
	shape.ShowWhenReady(win, diag.Default)

	sess := &session{window: win}
	page := win.Page()
	// #1276: the page's theme background decides the hidden title bar's
	// button glyphs, so 深色 pages do not have dark glyphs on a dark bar.
	shape.FollowPageTheme(win)
	// B6: the close request is the first step of the exit chain, so it is on
	// record before anything gets to refuse or delay it.
	win.OnClose(func(*mygo.CloseEvent) { diag.Log(diag.WindowCloseRequested()) })
	page.OnDidFailLoad(func(err *mygo.LoadError) {
		sess.failure = err
		// A load failure the host cannot repair must end the process with its
		// own code, not leave a blank window behind.
		mygo.App.Quit()
	})
	page.OnDidNavigate(func(url string) {
		log.Printf("navigated to %s after %s", url, time.Since(started).Round(time.Millisecond))
	})
	page.OnDidFinishLoad(func() {
		log.Printf("ready mode=%s after %s", cfg.mode, time.Since(started).Round(time.Millisecond))
	// B1: a packaged app pulls its backend up itself. The development build
		// does not: `scripts/dev.ps1` hosts uvicorn, and a second backend would
		// be a second database owner.
		if cfg.mode == modeRelease {
			go func() {
				diag.Log(diag.BackendAutostartBegin())
				_, err := manager.Start(context.Background())
				diag.Log(diag.BackendAutostartFinished(err == nil))
				if err != nil {
					log.Printf("backend autostart: %v", err)
				}
			}()
		}
	})
	return sess
}
