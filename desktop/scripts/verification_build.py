"""Build and stage the Windows journey driver's Go/Vite artifacts, inside WSL."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

EXES = ("zhifan-desktop.exe", "zhifan-desktop-release.exe", "mygo-automation.exe")
# These are generated or installed, not source roots for the supported locked
# build. Vite and tsc update their own caches during a build.
GENERATED = {"desktop/build", "desktop/.mygo", "frontend/dist", "frontend/node_modules"}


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
    # Same-worktree proof only. Linux inode + ctime_ns changes on writes, even
    # when byte count and mtime are restored. No source/credential content is
    # read or copied into the manifest. Committed, staged, unstaged and new
    # repo-visible paths are covered, including imported sibling directories.
    names = subprocess.check_output(["git", "ls-files", "-coz", "--exclude-standard"], cwd=repo)
    paths = {os.fsdecode(n) for n in names.split(b"\0") if n}
    # Compilers can also consume gitignored files (e.g. an embedded asset).
    for root in ("frontend", "desktop"):
        for parent, dirs, files in os.walk(repo / root):
            base = Path(parent).relative_to(repo)
            dirs[:] = [d for d in dirs if (base / d).as_posix() not in GENERATED
                       and d != "__pycache__"]
            paths.update((base / n).as_posix() for n in files)
            paths.update((base / d).as_posix() for d in dirs if (repo / base / d).is_symlink())
    sha = hashlib.sha256(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo))
    reusable = True
    for name in sorted(paths):
        path = repo / name
        try:
            st = path.lstat()
        except FileNotFoundError:  # A tracked deletion.
            continue
        if not stat.S_ISREG(st.st_mode):  # A symlink/submodule may resolve outside this tree.
            reusable = False
        sha.update(os.fsencode(name) + b"\0")
        sha.update(f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_ctime_ns}\0".encode())
    return sha.hexdigest(), reusable


def outputs(bin_dir, dist):
    if not (dist / "index.html").is_file():
        raise ValueError("missing frontend dist/index.html")
    files = [(n, bin_dir / n) for n in EXES]
    files.extend(("dist/" + p.relative_to(dist).as_posix(), p) for p in dist.rglob("*") if p.is_file())
    return digest(files)


def cacheable(repo):
    # Don't inspect or fingerprint custom environment values. Cold verification
    # still works; never reuse an artifact compiled with such overrides.
    if (any((repo / "frontend" / f).exists() for f in
            (".env", ".env.local", ".env.production", ".env.production.local"))
            or any(k.startswith(("VITE_", "TAURI_")) or k in ("GOFLAGS", "NODE_OPTIONS", "NODE_ENV")
                   for k in os.environ)):
        return False
    desktop = repo / "desktop"
    if (desktop / "go.mod").exists():
        # go env resolves upward discovery, GOENV settings and explicit GOWORK;
        # reading only os.environ would miss an ambient parent go.work.
        settings = json.loads(subprocess.check_output(["go", "env", "-json", "GOWORK", "GOFLAGS"], cwd=desktop))
        module = json.loads(subprocess.check_output(["go", "mod", "edit", "-json"], cwd=desktop))
        if (settings["GOWORK"] not in ("", "off") or settings["GOFLAGS"]
                or any(not r["New"].get("Version") for r in module.get("Replace") or [])):
            return False
    lock = repo / "frontend/package-lock.json"
    if lock.exists():
        dependencies = json.loads(lock.read_bytes()).get("packages", {}).values()
        if any(d.get("link") or d.get("resolved", "").startswith("file:") for d in dependencies):
            return False
    return True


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
        before, reusable = inputs(repo)
        if reuse:
            if not stamp.is_file() or not reusable or not cacheable(repo):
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
        if inputs(repo) != (before, reusable):
            raise ValueError("source changed during verification staging; rerun")
        result = {"inputs": before, "artifacts": expected}
        if not reuse and reusable and cacheable(repo):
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
