"""Build and stage the Windows journey driver's Go/Vite artifacts, inside WSL."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

EXES = ("zhifan-desktop.exe", "zhifan-desktop-release.exe", "mygo-automation.exe")
# Positive scope: don't walk HOME, backend data, node_modules, or provider configs.
INPUTS = (
    ".node-version", "VERSION.json", "frontend/package*.json", "frontend/tsconfig*.json",
    "frontend/vite.config.*", "frontend/index.html", "frontend/app-icon.png", "frontend/src", "frontend/public",
    "desktop/*.go", "desktop/go.mod", "desktop/go.sum", "desktop/mygo.json", "desktop/internal",
    "scripts/frontend-node.sh", "desktop/scripts/verification_build.py",
)


def digest(files):
    result = hashlib.sha256()
    for name, path in sorted(files):
        if path.is_symlink():
            raise ValueError(f"unsupported build-input/output symlink: {name}")
        with path.open("rb") as stream:
            value = hashlib.file_digest(stream, "sha256").digest()
        result.update(os.fsencode(name) + b"\0" + value)
    return result.hexdigest()


def inputs(repo):
    # Read actual build trees. A newly imported, even gitignored, source file
    # changes the proof. Fail closed on links and private-looking input files.
    paths = set()
    for pattern in INPUTS:
        for root in repo.glob(pattern):
            for path in (root.rglob("*") if root.is_dir() and not root.is_symlink() else [root]):
                if path.is_symlink():
                    raise ValueError("unsupported symlink in verification build inputs")
                if path.is_file():
                    if path.name.startswith(".env") or path.suffix in (".key", ".pem"):
                        raise ValueError("private configuration is not a verification build input")
                    paths.add(path)
    return digest((str(p.relative_to(repo)), p) for p in paths)


def outputs(bin_dir, dist):
    if not (dist / "index.html").is_file():
        raise ValueError("missing frontend dist/index.html")
    files = [(n, bin_dir / n) for n in EXES]
    files.extend(("dist/" + p.relative_to(dist).as_posix(), p) for p in dist.rglob("*") if p.is_file())
    return digest(files)


def cacheable(repo):
    # Don't inspect or fingerprint custom environment values. Cold verification
    # still works; never reuse an artifact compiled with such overrides.
    return not (any((repo / "frontend" / f).exists() for f in
                    (".env", ".env.local", ".env.production", ".env.production.local"))
                or any(k.startswith(("VITE_", "TAURI_")) or k in ("GOFLAGS", "NODE_OPTIONS", "NODE_ENV")
                       for k in os.environ))


def compile_artifacts(repo):
    desktop = repo / "desktop"

    def run(args, env=None):
        subprocess.run(args, cwd=desktop, env=env, check=True, stdout=sys.stderr)

    run(["go", "vet", "./..."])
    run(["go", "build", "-o", "build/", "./..."])
    env = dict(os.environ, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0")
    for name, flags, target in (
        (EXES[0], ["-tags", "e2e", "-trimpath"], "."),
        (EXES[1], ["-trimpath"], "."),
        (EXES[2], [], "github.com/egoist/mygo/plugins/automation/cmd/mygo-automation"),
    ):
        run(["go", "build", *flags, "-o", "build/" + name, target], env)
    run(["bash", str(repo / "scripts/frontend-node.sh"), "npm", "run", "build"])


def prepare(repo, stage, reuse, build_fn=compile_artifacts):
    bins, dist = repo / "desktop/build", repo / "frontend/dist"
    bins.mkdir(parents=True, exist_ok=True)
    stamp = bins / "verification-artifacts-v1.json"
    # Two warm readers may stage concurrently; a fresh compile publishes only
    # after success, never while another driver is copying an older generation.
    with (bins / ".verification.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH if reuse else fcntl.LOCK_EX)
        before = inputs(repo)
        if reuse:
            if not stamp.is_file() or not cacheable(repo):
                raise ValueError("no reusable verification build; rerun without -ReuseBuild")
            recorded = json.loads(stamp.read_text())
            if before != recorded["inputs"]:
                raise ValueError("build inputs changed; rerun without -ReuseBuild")
            expected = recorded["artifacts"]
        else:
            stamp.unlink(missing_ok=True)
            build_fn(repo)  # Always build Vite, even if an old index.html exists.
            expected = outputs(bins, dist)
        for name in EXES:
            shutil.copyfile(bins / name, stage / name)
        shutil.copytree(dist, stage / "dist", dirs_exist_ok=True)
        if outputs(stage, stage / "dist") != expected:
            raise ValueError("staged artifact bytes differ; rerun without -ReuseBuild")
        if inputs(repo) != before:
            raise ValueError("source changed during verification staging; rerun")
        result = {"inputs": before, "artifacts": expected}
        if not reuse and cacheable(repo):
            stamp.write_text(json.dumps(result))
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    # wsl.exe starts a non-login process; use the same developer toolchains.
    os.environ["PATH"] = os.pathsep.join((str(Path.home() / ".local/bin"),
                                         str(Path.home() / ".local/node/current/bin"),
                                         os.environ.get("PATH", "")))
    try:
        print(json.dumps(prepare(Path(__file__).resolve().parents[2], args.stage, args.reuse)))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"verification build: {exc}")
