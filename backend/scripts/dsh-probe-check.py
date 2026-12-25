#!/usr/bin/env python3
"""从应用外重放装配阶段的三条 DSH 探针，并逐条打印耗时与退出码。

装配失败时 ``no_runtime`` 只带一句原因；应用内卡住时，安装版看起来和使用错误
二进制、磁盘冷启动一模一样。这个脚本按同一个顺序、同一套 child 环境
（``app.services.agent.child_env``）、同样三个 patch 和隔离的 ``DSH_HOME``
跑三条探针，一条命令就能看到卡在哪一步、花了多久、退出码是多少。

    bash scripts/backend-python.sh scripts/dsh-probe-check.py
    bash scripts/backend-python.sh scripts/dsh-probe-check.py --dsh-bin /opt/dsh/dsh
    bash scripts/backend-python.sh scripts/dsh-probe-check.py --timeout 60

只读：探针只在临时目录里写盘，不打开应用数据库，也不需要网络。版本与模块
清单的判定权仍在装配与 ``backend/tests/test_agent_runtime_assembly.py``，这里
只把实测值摆出来便于对照，不复刻那套校验。
"""

from __future__ import annotations

import argparse
import importlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
STATUS_LABELS = {"TimeoutExpired": "timeout"}


def _ensure_worktree_import() -> None:
    backend = str(BACKEND)
    if sys.path[:1] != [backend]:
        if backend in sys.path:
            sys.path.remove(backend)
        sys.path.insert(0, backend)
    app_module = importlib.import_module("app")
    app_file = Path(app_module.__file__).resolve()
    if BACKEND not in app_file.parents:
        raise SystemExit(
            "refusing to run: app imported from "
            f"{app_file}, not from this worktree ({BACKEND})."
        )


def _probe_plan(patch: Path, persona: Path, profile_patch: Path, profile: str):
    return (
        ("version", ("--version",)),
        ("default-config", ("--profile", profile, "--dump-default-config")),
        (
            "effective-config",
            (
                "--profile", profile,
                "--patch", str(patch),
                "--patch", str(persona),
                "--patch", str(profile_patch),
                "--dump-config",
            ),
        ),
    )


def _captured(handle) -> str:
    handle.seek(0)
    return handle.read().decode("utf-8", "replace")


def _run_probe(launch, args, home: Path, timeout: float) -> dict[str, object]:
    from app.services.agent.child_env import child_environment

    environment = child_environment({
        "DSH_HOME": str(home),
        "DSH_TELEMETRY_DISABLED": "1",
    })
    started = time.monotonic()
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        try:
            result = subprocess.run(
                [*launch, *args],
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                timeout=timeout,
                env=environment,
                cwd=str(home),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "status": type(exc).__name__,
                "seconds": time.monotonic() - started,
                "stdout": "",
                "stderr": (_captured(err_file).strip() or str(exc)),
            }
        return {
            "status": result.returncode,
            "seconds": time.monotonic() - started,
            "stdout": _captured(out_file),
            "stderr": _captured(err_file).strip(),
        }


def _first_line(text: str, limit: int = 160) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}..."


def _report(name: str, argv: tuple[str, ...], outcome: dict[str, object]) -> str:
    status = outcome["status"]
    label = STATUS_LABELS.get(str(status), str(status))
    seconds = float(outcome["seconds"])
    row = f"{name:<17}{label:>8}{seconds:>9.2f}s"
    if status == 0:
        return row
    detail = _first_line(str(outcome["stderr"]) or str(outcome["stdout"]))
    return f"{row}  {' '.join(argv)}\n{'':<34}{detail}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--dsh-bin",
        default="",
        help="explicit executable; default resolves the way assembly does",
    )
    parser.add_argument(
        "--profile",
        default="",
        help="launch profile to probe; default is the assembly profile",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=0.0,
        help="seconds per probe; default is the assembly bound",
    )
    args = parser.parse_args(argv)

    _ensure_worktree_import()
    from app.services.agent.child_env import inherited_names
    from app.services.agent.dsh_runtime import DEFAULT_PROFILE
    from app.services.agent.learning_profile import (
        PROFILE_DIRNAME,
        materialize_learning_profile,
    )
    from app.services.agent.runtime_assembly import (
        CONVERGENCE_PATCH_FILENAME,
        DSH_PROBE_TIMEOUT_SECONDS,
        EXPECTED_DSH_VERSION,
        PERSONA_PATCH_FILENAME,
        convergence_patch_text,
        persona_patch_text,
        resolve_dsh_launch,
    )

    explicit = Path(args.dsh_bin) if args.dsh_bin else None
    launch = resolve_dsh_launch(explicit)
    if not launch:
        print(
            "no usable DSH executable: assembly stops before probing "
            "(no_runtime); pass --dsh-bin",
            file=sys.stderr,
        )
        return 2

    timeout = args.timeout or DSH_PROBE_TIMEOUT_SECONDS
    launch_profile = args.profile or DEFAULT_PROFILE
    print(f"dsh = {' '.join(launch)}")
    print(f"pinned version = {EXPECTED_DSH_VERSION}")
    print(f"profile = {launch_profile}")
    print(f"probe timeout = {timeout:.1f}s per probe")
    print(f"inherited env = {', '.join(inherited_names()) or '<none>'}")
    print("")

    with tempfile.TemporaryDirectory(prefix="dsh-probe-check-") as temporary:
        root = Path(temporary).resolve()
        home = root / "isolated-home"
        home.mkdir(mode=0o700)
        patch = root / CONVERGENCE_PATCH_FILENAME
        persona = root / PERSONA_PATCH_FILENAME
        patch.write_text(convergence_patch_text(), encoding="utf-8", newline="\n")
        persona.write_text(persona_patch_text(), encoding="utf-8", newline="\n")
        profile = materialize_learning_profile(root / PROFILE_DIRNAME)

        print(f"{'step':<17}{'status':>8}{'elapsed':>10}")
        total = 0.0
        version_output = ""
        failed: list[str] = []
        probes = _probe_plan(patch, persona, profile.patch, launch_profile)
        for name, probe_args in probes:
            outcome = _run_probe(launch, probe_args, home, timeout)
            total += float(outcome["seconds"])
            if name == "version" and outcome["status"] == 0:
                version_output = str(outcome["stdout"]).strip()
            if outcome["status"] != 0:
                failed.append(name)
            print(_report(name, probe_args, outcome))

    print("")
    print(f"total = {total:.2f}s across three probes")
    if version_output:
        same = version_output == EXPECTED_DSH_VERSION
        verdict = "matches" if same else "differs from"
        print(f"observed version = {version_output} ({verdict} pinned)")
    if failed:
        print(f"verdict: {', '.join(failed)} did not exit 0; assembly would")
        print("name that step in reasonDetail (no_runtime)")
        return 1
    print("verdict: all three probes exited 0 — they are not the reason for no_runtime")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
