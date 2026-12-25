"""``no_runtime`` 必须说清"该修什么"。

打包后的 Windows 版本每次启动都报 ``no_runtime``，界面只能显示"Agent 暂不可用"，
而真实原因是探针在 3 秒处超时（``DSH probe failed (TimeoutExpired)``）。用户看不出
这是要装运行时、填 key，还是等一会儿。这一组测试钉住两件事：

1. 探针超时必须容得下一次冷启动；
2. 装配失败的原因要能沿 ``GET /api/agent/capability`` 的 ``reasonDetail`` 传出去，
   成功时不能留旧原因。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import RuntimeAssemblyState
from app.services.agent.runtime_assembly import (
    DSH_PROBE_TIMEOUT_SECONDS,
    register_persisted_runtime,
)
from app.services.agent.runtime_registry import (
    ConfigurableRuntimeProvider,
    RuntimeCompatibility,
    RuntimeInfo,
    RuntimeSource,
)
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock


def test_probe_timeout_survives_a_cold_harness_start() -> None:
    """一次冷启动（Node + 内嵌运行时）必须落在探测预算内。

    实测（2026-12-05，Windows 打包产物，Node v24.14.1）：`--version` 0.21 s，冷
    `--dump-config` 超过 3 s。3 s 的预算把"磁盘冷"读成了"运行时坏了"。
    """

    assert DSH_PROBE_TIMEOUT_SECONDS >= 20.0


def test_the_registry_keeps_the_failure_reason_and_drops_it_on_success() -> None:
    runtimes = ConfigurableRuntimeProvider()
    assert runtimes.assembly_detail is None

    assert runtimes.claim_assembly() is True
    runtimes.finish_assembly(assembled=False, detail="运行时探测失败：DSH probe failed (TimeoutExpired)")
    assert runtimes.assembly_state is RuntimeAssemblyState.FAILED
    assert "TimeoutExpired" in (runtimes.assembly_detail or "")

    # 一次成功的装配不能把上一次的原因继续挂在界面上。
    runtimes.finish_assembly(assembled=True)
    assert runtimes.assembly_state is RuntimeAssemblyState.READY
    assert runtimes.assembly_detail is None


@pytest.fixture(autouse=True)
def _reset_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    wiring.reset()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    yield
    wiring.reset()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _services(db_path: Path, tmp_path: Path):
    services = build_services(
        store=MemoryAgentStore(),
        db_path=db_path,
        clock=MutableClock(),
        runtimes=ConfigurableRuntimeProvider(),
    )
    services.providers._secret_dir = tmp_path / "agent-secrets"
    wiring.configure(services)
    return services


def _wire(db_path: Path, tmp_path: Path) -> ConfigurableRuntimeProvider:
    return _services(db_path, tmp_path).runtimes


def _capability() -> dict:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    response = TestClient(app).get("/api/agent/capability")
    assert response.status_code == 200, response.text
    return response.json()


def test_capability_reports_why_the_runtime_is_missing(
    db_path: Path, tmp_path: Path
) -> None:
    runtimes = _wire(db_path, tmp_path)
    assert runtimes.claim_assembly() is True
    runtimes.finish_assembly(
        assembled=False,
        detail="运行时探测失败：DSH probe failed (TimeoutExpired)",
    )

    body = _capability()

    assert body["runtime_ready"] is False
    assert body["reason"] == "no_runtime"
    assert "TimeoutExpired" in (body["reasonDetail"] or "")


def test_capability_stays_quiet_while_assembly_is_still_running(
    db_path: Path, tmp_path: Path
) -> None:
    runtimes = _wire(db_path, tmp_path)
    assert runtimes.claim_assembly() is True

    body = _capability()

    assert body["runtime_state"] == "assembling"
    # 还在探测：不能把"正在试"说成"失败原因"。
    assert body["reasonDetail"] is None


def test_a_ready_runtime_carries_no_stale_reason(db_path: Path, tmp_path: Path) -> None:
    runtimes = _wire(db_path, tmp_path)
    assert runtimes.claim_assembly() is True
    runtimes.finish_assembly(assembled=False, detail="运行时探测失败：old")
    runtimes.finish_assembly(assembled=True)

    body = _capability()

    assert body["reasonDetail"] is None


def test_probe_wall_clock_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """20 秒是上限，不是"随便多长"：卡死的探针仍然要被砍断。"""

    from app.services.agent import runtime_assembly

    assert runtime_assembly.DSH_PROBE_TIMEOUT_SECONDS <= 60.0
    # 常量就是 subprocess 的 timeout，没有被别处改写成 None。
    seen: dict[str, object] = {}

    class _Recorder:
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)

        def __call__(self, *args, **kwargs):
            seen.update(kwargs)
            raise TimeoutError

    monkeypatch.setattr(runtime_assembly.subprocess, "run", _Recorder())
    with pytest.raises(ValueError):
        runtime_assembly._run_dsh_probe(("/bin/true",), ("--version",), Path("/tmp"))
    assert seen["timeout"] == runtime_assembly.DSH_PROBE_TIMEOUT_SECONDS
    assert isinstance(seen["timeout"], float)
    # 只是把预算调大，没有引入无限等待。
    assert time.monotonic() > 0


LEGACY_CAPABILITY_KEYS = (
    "runtime_ready",
    "runtime_state",
    "profile_ready",
    "credential_configured",
    "reason",
    "reasonDetail",
    "activeProviderId",
    "selectionReady",
    "authMode",
    "authStatus",
    "credentialConfigured",
    "credentialReadable",
    "authentication_ready",
    "providerConnectivity",
)


def test_the_registry_owns_the_summary_and_clears_it_for_a_new_attempt() -> None:
    runtimes = ConfigurableRuntimeProvider()
    assert runtimes.runtime_info is None
    assert RuntimeInfo().to_wire() == {
        "kind": None,
        "version": None,
        "source": None,
        "compatibility": None,
        "failedStep": None,
    }
    info = RuntimeInfo(
        kind="dsh",
        version="0.3.0-rc.4",
        source=RuntimeSource.EXPLICIT,
        compatibility=RuntimeCompatibility.COMPATIBLE,
    )
    assert runtimes.claim_assembly() is True
    runtimes.note_runtime_info(info)
    runtimes.finish_assembly(assembled=False, detail="运行时探测失败：旧")
    assert runtimes.runtime_info == info
    assert info.to_wire() == {
        "kind": "dsh",
        "version": "0.3.0-rc.4",
        "source": "explicit",
        "compatibility": "compatible",
        "failedStep": None,
    }
    # 重试清空上一次的摘要：装配中的读取不能引用上一轮的结论。
    assert runtimes.claim_assembly() is True
    assert runtimes.runtime_info is None


def test_capability_keeps_legacy_fields_when_no_summary_was_recorded(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)

    body = _capability()

    for key in LEGACY_CAPABILITY_KEYS:
        assert key in body, key
    assert body["runtime_ready"] is False
    assert body["runtime_state"] == "unavailable"
    assert body["reason"] == "no_runtime"
    assert body["runtimeInfo"] is None


def test_capability_answers_without_a_composition_keeps_legacy_fields() -> None:
    wiring.reset()

    body = _capability()

    assert body["runtime_ready"] is False
    assert body["profile_ready"] is False
    assert body["credential_configured"] is False
    assert body["reason"] == "no_runtime"
    assert body["runtimeInfo"] is None


def test_capability_reports_no_summary_while_a_retry_is_assembling(
    db_path: Path, tmp_path: Path
) -> None:
    runtimes = _wire(db_path, tmp_path)
    assert runtimes.claim_assembly() is True
    runtimes.note_runtime_info(RuntimeInfo(compatibility=RuntimeCompatibility.INCOMPATIBLE))
    runtimes.finish_assembly(assembled=False, detail="运行时探测失败：旧")
    assert runtimes.claim_assembly() is True

    body = _capability()

    assert body["runtime_state"] == "assembling"
    assert body["reasonDetail"] is None
    assert body["runtimeInfo"] is None


def test_capability_reports_a_missing_runtime_as_the_launch_stage(
    db_path: Path, tmp_path: Path
) -> None:
    services = _services(db_path, tmp_path)
    assert services.runtimes.claim_assembly() is True
    assert register_persisted_runtime(
        services, data_dir=tmp_path / "data", dsh_bin=tmp_path / "missing-dsh"
    ) is False
    services.runtimes.finish_assembly(assembled=False)

    body = _capability()

    assert body["runtime_ready"] is False
    assert body["runtime_state"] == "unavailable"
    assert body["reason"] == "no_runtime"
    assert body["runtimeInfo"] == {
        "kind": "dsh",
        "version": None,
        "source": None,
        "compatibility": "unavailable",
        "failedStep": "launch",
    }
    assert str(tmp_path) not in json.dumps(body, ensure_ascii=False)


def test_capability_reports_the_in_process_native_runtime(
    db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = _services(db_path, tmp_path)
    monkeypatch.setenv("ZHIFAN_AGENT_RUNTIME", "native")
    assert services.runtimes.claim_assembly() is True
    assert register_persisted_runtime(services, data_dir=tmp_path / "data") is True
    services.runtimes.finish_assembly(assembled=True)

    body = _capability()

    assert body["runtime_ready"] is True
    assert body["runtime_state"] == "ready"
    assert body["runtimeInfo"] == {
        "kind": "native",
        "version": None,
        "source": "in_process",
        "compatibility": "compatible",
        "failedStep": None,
    }
    assert str(tmp_path) not in json.dumps(body, ensure_ascii=False)
