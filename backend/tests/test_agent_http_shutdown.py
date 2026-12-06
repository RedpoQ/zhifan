"""Exercise the real Uvicorn lifespan with a live DSH protocol fixture."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest
import uvicorn

from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent_store_sqlite import build_store
from tests.agent_support import default_profile
from tests.test_agent_dsh_runtime import _install_interpreter_launch, make_runtime


def test_http_shutdown_signal_settles_run_and_reaps_dsh(tmp_path):
    env = {**os.environ, "ZHIFAN_IPC_DATA_DIR": str(tmp_path / "data"),
           "ZHIFAN_ALLOW_EMPTY_DATA": "1"}
    args = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    with (tmp_path / "uvicorn.log").open("w") as log, subprocess.Popen(
        [sys.executable, "-m", "tests.test_agent_http_shutdown", str(tmp_path)],
        env=env, stdout=log, stderr=subprocess.STDOUT, **args,
    ) as server:
        try:
            ready = tmp_path / "ready.json"
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and server.poll() is None:
                if ready.exists():
                    port, run_id = json.loads(ready.read_text())
                    try:
                        with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                            assert response.status == 200
                        break
                    except URLError:
                        pass
                time.sleep(0.05)
            else:
                pytest.fail((tmp_path / "uvicorn.log").read_text())
            store = build_store(tmp_path / "data" / "index" / "zhifan.sqlite3")
            assert store.get_run(run_id).state == RunState.RUNNING
            server.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
            assert server.wait(timeout=15) == 0, (tmp_path / "uvicorn.log").read_text()
            observed = json.loads((tmp_path / "shutdown.json").read_text())
            assert observed == [RunState.INTERRUPTED, False], "run state and DSH child liveness"
            assert store.get_run(run_id).state == RunState.INTERRUPTED
            assert [e.type for e in store.list_events(run_id)].count(EventType.TERMINAL) == 1
        finally:
            if server.poll() is None:
                server.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()


def _serve(directory: Path) -> None:
    from app.main import app
    from app.services.agent.wiring import peek_services

    with pytest.MonkeyPatch.context() as patch, socket.socket() as listener:
        _install_interpreter_launch(patch)
        runtime, _ = make_runtime(directory, mode="hang")
        listener.bind(("127.0.0.1", 0))
        handle = process = None

        @app.on_event("startup")
        def start_run():
            runs = peek_services().runs
            conversation = peek_services().conversations.create(title="HTTP shutdown")
            run = runs.create_run(
                conversation_id=conversation.id,
                user_input="ping",
                runtime_kind=runtime.kind,
                config=default_profile().snapshot(),
            )
            runs.start_run(run.id, adapter=runtime)
            port_file = directory / "port.tmp"
            port_file.write_text(json.dumps([listener.getsockname()[1], run.id]))
            port_file.replace(directory / "ready.json")

        start = runtime.start

        def capture_process(request, callbacks):
            nonlocal handle, process
            handle = start(request, callbacks)
            process = runtime._sessions[handle.run_id].process.proc
            return handle

        patch.setattr(runtime, "start", capture_process)
        # Uvicorn re-raises its captured signal after completing the lifespan.
        # Keep the fixture alive long enough to observe and clean up the child.
        signal.signal(signal.SIGBREAK if os.name == "nt" else signal.SIGTERM, lambda *_: None)
        try:
            uvicorn.Server(uvicorn.Config(app)).run(sockets=[listener])
        finally:
            if process is not None:
                run = peek_services().runs.get_run(handle.run_id)
                (directory / "shutdown.json").write_text(json.dumps([run.state, process.poll() is None]))
                runtime.close(handle, timeout_seconds=1)


if __name__ == "__main__":
    _serve(Path(sys.argv[1]))
