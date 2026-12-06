"""Cancel a real DSH test process before its handle reaches RunService."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.services.agent.runtime_adapter import EventType, RunState
from tests.agent_support import default_profile, make_services
from tests.test_agent_dsh_runtime import _install_interpreter_launch, make_runtime


@pytest.mark.parametrize("stop", ["cancel", "shutdown"])
def test_stop_during_adapter_start_reaps_the_dsh_process(tmp_path, monkeypatch, stop):
    _install_interpreter_launch(monkeypatch)
    runtime, _ = make_runtime(tmp_path, mode="hang")
    services, store, _ = make_services()
    run = services.runs.create_run(
        conversation_id=services.conversations.create(title="startup race").id,
        user_input="ping",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    entered = Event()
    release = Event()
    start = runtime.start
    launched = []

    def hold_handle(request, callbacks):
        handle = start(request, callbacks)
        process = runtime._sessions[handle.run_id].process.proc
        launched.append((handle, process))
        entered.set()
        assert release.wait(10)
        return handle

    monkeypatch.setattr(runtime, "start", hold_handle)
    with ThreadPoolExecutor(max_workers=1) as pool:
        starting = pool.submit(services.runs.start_run, run.id, adapter=runtime)
        try:
            assert entered.wait(10)
            assert launched[0][1].poll() is None
            if stop == "shutdown":
                services.runs.shutdown()
                expected = RunState.INTERRUPTED
            else:
                services.runs.cancel(run.id)
                expected = RunState.CANCELLED
            state_at_stop = services.runs.get_run(run.id).state
        finally:
            release.set()
        try:
            assert starting.result(timeout=10).state == expected
            assert state_at_stop == expected
            assert launched[0][1].poll() is not None, "DSH child survived the stop"
            assert services.runs.get_run(run.id).state == expected
            assert [e.type for e in store.list_events(run.id)].count(EventType.TERMINAL) == 1
        finally:
            runtime.close(launched[0][0], timeout_seconds=1)
