"""Check the live MyGo/WebKitGTK window against the isolated browser run."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]


def drive(evidence: Path, url: str, work: Path) -> None:
    state = json.loads((evidence / "browser-result.json").read_text())
    history = f"/history/{state['documentId']}/{state['recall']['attemptId']}"
    host = work / "zhifan"
    client = work / "mygo-automation"
    for binary, flags in [
        (host, ["-tags=e2e", "."]),
        (client, ["github.com/egoist/mygo/plugins/automation/cmd/mygo-automation"]),
    ]:
        subprocess.run(["go", "build", "-o", binary, *flags], cwd=DESKTOP, check=True)
    socket = work / "app.sock"
    env = {
        **os.environ,
        "HOME": str(work),
        "XDG_CACHE_HOME": str(work / "cache"),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_CONFIG_HOME": str(work / "config"),
        "ZHIFAN_IPC_DATA_DIR": str(work / "ipc"),
        "ZHIFAN_LLM_ENABLED": "0",
        "ZHIFAN_HOST_MODE": "dev",
        "VITE_DEV_URL": url,
        "MYGO_AUTOMATION": str(socket),
        "MYGO_AUTOMATION_SESSION": work.name,
    }

    def run(*args: str) -> str:
        return subprocess.check_output([client, *args], env=env, text=True, timeout=10).strip()

    def wait_for(condition, description: str) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"host exited {process.returncode}, see linux-host.log")
            if condition():
                return
            time.sleep(0.25)
        raise TimeoutError(description)

    with (evidence / "linux-host.log").open("w") as log:
        process = subprocess.Popen([host], cwd=DESKTOP, env=env, stdout=log, stderr=log)
        try:
            wait_for(socket.is_socket, "MyGo automation socket")
            run("open")
            windows = run("windows")
            (evidence / "linux-windows.txt").write_text(windows + "\n")
            wait_for(lambda: run("eval", "return location.origin") == url, "isolated dev URL")
            wait_for(lambda: run("eval", "return document.querySelector('[data-nav-id=threads]')?.title") == "今天", "today navigation")
            run("eval", f"location.assign({json.dumps(history)})")
            probe = """return JSON.stringify({
                path: location.pathname,
                answer: document.querySelector('[data-record-status=self_checked] > pre')?.textContent,
                choice: document.querySelector('[data-record-status] input:checked')?.value,
                status: document.querySelector('[data-record-status]')?.dataset.recordEvaluationStatus,
                reference: !!document.querySelector('[data-reference-status=present]'),
                bridge: typeof window.mygo?.call === 'function'
            })"""
            def restored() -> bool:
                try:
                    result = json.loads(run("eval", probe))
                except Exception:
                    return False
                (evidence / "linux-history.json").write_text(json.dumps(result, ensure_ascii=False))
                return result == {
                    "path": history,
                    "answer": state["recall"]["rawAnswer"],
                    "choice": "PARTIALLY_MATCHES",
                    "status": "unknown",
                    "reference": True,
                    "bridge": True,
                }

            wait_for(restored, "saved recall in native window, see linux-history.json")
            screenshot = evidence / "linux-history.png"
            run("screenshot", str(screenshot))
            if not screenshot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("invalid native screenshot")
            run("close")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    print("PASS: Linux MyGo history readback (WebKitGTK, dev HTTP)")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="zf-mygo-", dir="/tmp") as directory:
        drive(Path(sys.argv[1]), sys.argv[2], Path(directory))
