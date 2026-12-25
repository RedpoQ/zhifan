package main

import (
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
)

// Environment variables the host reads before it opens a window.
const (
	// envMode picks which frontend the window shows: "dev" (default) loads
	// the Vite dev server, "release" serves the built frontend from disk.
	envMode = "ZHIFAN_HOST_MODE"
	// envDevURL overrides the dev server URL.
	envDevURL = "VITE_DEV_URL"
	// envDist overrides the built frontend directory.
	envDist = "ZHIFAN_DESKTOP_DIST"
)

// Defaults of the release our window shows.
const (
	defaultDevURL = "http://127.0.0.1:5173"
	// defaultDistDir is relative to the repository root and to the binary.
	defaultDistDir = "frontend/dist"
	windowTitle    = "知返"
	// Window geometry and the colour the window shows until the page paints,
	// both as `docs/MYGO_HOST_CONTRACT.md` §W4 records them.
	windowWidth      = 1200
	windowHeight     = 800
	windowMinWidth   = 760
	windowMinHeight  = 560
	windowBackground = "#F8F8F7"
)

// loadMode is which frontend the window shows.
type loadMode string

const (
	// modeDev loads the Vite dev server at cfg.devURL.
	modeDev loadMode = "dev"
	// modeRelease serves cfg.dist from the mygo:// scheme, with no dev server.
	modeRelease loadMode = "release"
)

// config is the resolved launch configuration of one process.
type config struct {
	mode   loadMode
	devURL string
	dist   string
}

// target is the URL the window loads: absolute in dev mode, and a page of the
// app's own frontend in release mode.
func (c config) target() string {
	if c.mode == modeDev {
		return c.devURL
	}
	return "/"
}

// trustedOrigins are the extra origins allowed to call the bound methods.
// The dev server is a regular http origin, so it must be listed; release
// builds load `mygo://localhost/`, which MyGo trusts on its own.
func (c config) trustedOrigins() []string {
	if c.mode == modeDev {
		return []string{c.devURL}
	}
	return nil
}

// loadConfig reads and validates the launch configuration.
func loadConfig() (config, error) {
	cfg := config{
		mode:   modeDev,
		devURL: strings.TrimSpace(os.Getenv(envDevURL)),
		dist:   strings.TrimSpace(os.Getenv(envDist)),
	}
	if cfg.devURL == "" {
		cfg.devURL = defaultDevURL
	}
	// An unset mode is a release build. The rule is the other way round on
	// purpose: a packaged app is launched by a user, while every development
	// entry point that wants the dev server says so (`desktop/scripts/dev.ps1`).
	// A default of "dev" made the installed app look for Vite 5173 and exit 2.
	switch strings.ToLower(strings.TrimSpace(os.Getenv(envMode))) {
	case "", string(modeRelease):
		cfg.mode = modeRelease
	case string(modeDev):
		cfg.mode = modeDev
	default:
		return config{}, usagef("%s must be %q or %q, got %q", envMode, modeDev, modeRelease, os.Getenv(envMode))
	}

	if cfg.mode == modeDev {
		u, err := url.Parse(cfg.devURL)
		if err != nil || u.Scheme == "" || u.Host == "" {
			return config{}, usagef("%s must be an absolute http URL, got %q", envDevURL, cfg.devURL)
		}
		if u.Scheme != "http" && u.Scheme != "https" {
			return config{}, usagef("%s must use http or https, got %q", envDevURL, cfg.devURL)
		}
		cfg.devURL = strings.TrimSuffix(cfg.devURL, "/")
		return cfg, nil
	}

	// A packaged build has the frontend embedded by `mygo build`, so a missing
	// directory is not a failure: the window's URL already resolves to
	// mygo://localhost/. Only a directory that was named but holds no index.html
	// is an error, because that is a build the caller expected and did not get.
	dist, err := resolveDist(cfg.dist)
	switch {
	case err == nil:
		cfg.dist = dist
	case cfg.dist != "":
		return config{}, err
	default:
		cfg.dist = ""
	}
	return cfg, nil
}

// resolveDist finds the built frontend: `frontend/dist` beside the working
// directory or beside the binary, unless the environment names one.
func resolveDist(given string) (string, error) {
	var candidates []string
	if given != "" {
		candidates = []string{given}
	} else {
		candidates = []string{defaultDistDir}
		if exe, err := os.Executable(); err == nil {
			candidates = append(candidates, filepath.Join(filepath.Dir(exe), filepath.Base(defaultDistDir)))
			candidates = append(candidates, filepath.Join(filepath.Dir(exe), defaultDistDir))
		}
	}
	checked := make([]string, 0, len(candidates))
	for _, candidate := range candidates {
		abs, err := filepath.Abs(candidate)
		if err != nil {
			checked = append(checked, candidate)
			continue
		}
		checked = append(checked, abs)
		index := filepath.Join(abs, "index.html")
		if info, err := os.Stat(index); err == nil && !info.IsDir() {
			return abs, nil
		}
	}
	return "", usagef("no built frontend: expected index.html in one of %s (build it with `cd frontend && npm run build`, or set %s)",
		strings.Join(checked, ", "), envDist)
}

// usagef is a configuration failure, reported with its own exit code.
func usagef(format string, args ...any) error {
	return &usageError{problem: fmt.Sprintf(format, args...)}
}

// usageError is a failure of the environment, not of the app.
type usageError struct{ problem string }

func (e *usageError) Error() string { return e.problem }
