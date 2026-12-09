//go:build e2e

// Package main links MyGo's automation plugin when the host is built with
// `-tags e2e`, and never otherwise.
//
// The plugin listens on the socket named by MYGO_AUTOMATION and lets
// `mygo-automation` read a window's page, run scripts in it and take
// screenshots. Release builds leave it out: `go build` without the tag compiles
// no such file, so a shipped host has no inspector listening.
package main

import (
	_ "github.com/egoist/mygo/plugins/automation"
)
