#!/usr/bin/env python3
"""Read-only readiness check for OpenCode Browse exploratory verification."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

BROWSE_EXTENSION_ID = "mfnicocicmmlkpjnaffgihfjhdgjkdjg"
CHROME_PROFILE_ROOTS = (".config/google-chrome", ".config/chromium")
BLOCKED = "BLOCKED"
PASS = "PASS"


def run(args, timeout=15, env=None):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "", f"not found: {args[0]}")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"timeout after {timeout}s")


def home_dir(env=None, home=None):
    env = os.environ if env is None else env
    if home is not None:
        return Path(home)
    return Path(env.get("HOME") or Path.home())


def find_browse(env=None):
    env = os.environ if env is None else env
    explicit = env.get("BROWSE_BIN")
    if explicit:
        path = Path(explicit)
        return path if path.is_file() and os.access(path, os.X_OK) else None
    found = shutil.which("browse", path=env.get("PATH"))
    return Path(found) if found else None


def extension_installs(home, extension_id=BROWSE_EXTENSION_ID):
    hits = []
    for root in CHROME_PROFILE_ROOTS:
        base = home / root
        if not base.is_dir():
            continue
        for profile in sorted(base.iterdir()):
            if profile.name != "Default" and not profile.name.startswith("Profile "):
                continue
            candidate = profile / "Extensions" / extension_id
            if candidate.is_dir():
                versions = sorted(item.name for item in candidate.iterdir() if item.is_dir())
                hits.append({"profile": str(profile), "versions": versions})
    return hits


def magpie_server(env=None):
    env = os.environ if env is None else env
    result = run(["magpie", "library", "mcp", "show", "browse"], env=env)
    if result.returncode != 0:
        return None, (result.stderr or result.stdout).strip()
    try:
        return json.loads(result.stdout), ""
    except ValueError:
        return {"raw": result.stdout.strip()}, ""


def doctor(env=None, home=None):
    env = os.environ if env is None else env
    home = home_dir(env, home)
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    binary = find_browse(env)
    if binary is None:
        add("browse-binary", BLOCKED,
            "browse CLI not installed; official step: curl -fsSL https://opencode.ai/browse/install | bash (or npx @opencode/browse install --agent none)")
    else:
        version = run([str(binary), "--version"], env=env)
        detail = version.stdout.strip() or version.stderr.strip() or "version unavailable"
        add("browse-binary", PASS if version.returncode == 0 else BLOCKED, f"{binary} ({detail})")

    installs = extension_installs(home)
    if installs:
        add("browse-extension", PASS, "; ".join(f"{item['profile']} versions={item['versions']}" for item in installs))
    else:
        add("browse-extension", BLOCKED,
            f"extension {BROWSE_EXTENSION_ID} not found in Chrome/Chromium profiles; install from Chrome Web Store in a dedicated isolated profile, then pair once")

    server, error = magpie_server(env)
    if server is None:
        add("magpie-mcp", BLOCKED,
            "magpie library has no browse server; after installing the CLI add it through Magpie: magpie library mcp add browse agents=pi -- <browse-path> mcp (backup ~/.config/magpie first)")
    else:
        agents = server.get("agents") if isinstance(server, dict) else None
        detail = f"agents={agents}" if agents else "registered in magpie library"
        add("magpie-mcp", PASS, detail)

    opencode = run(["opencode", "--version"], env=env)
    if opencode.returncode == 0:
        add("opencode", PASS, opencode.stdout.strip())
    else:
        add("opencode", BLOCKED, (opencode.stderr or opencode.stdout).strip() or "opencode CLI not found")

    payload = {
        "status": PASS if all(item["status"] == PASS for item in checks) else BLOCKED,
        "checks": checks,
        "manualSteps": [
            "backup ~/.config/magpie and ~/.config/opencode before any MCP change",
            "install browse CLI from the official source only, then add its MCP server through magpie library mcp (not by editing generated router files)",
            "install the Chrome Web Store extension in a dedicated isolated profile and pair it once with a one-time code",
            "run browse status --json and record the extension/relay state before any exploratory session",
        ],
        "privacyBoundary": [
            "never use the user's daily Chrome profile, cookies or login state",
            "open only the isolated local Zhifan backend and Vite origins",
            "exploratory sessions use an isolated test database and must not call a paid model without separate authorization",
        ],
    }
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only OpenCode Browse readiness check")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--home", default=None)
    args = parser.parse_args(argv)
    payload = doctor(os.environ, args.home)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for check in payload["checks"]:
            print(f"{check['status']:8} {check['name']}: {check['detail']}")
    return 0 if payload["status"] == PASS else 3


if __name__ == "__main__":
    sys.exit(main())
