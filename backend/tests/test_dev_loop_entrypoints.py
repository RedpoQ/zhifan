"""开发反馈循环入口脚本的契约。

`scripts/dev-backend.sh` 与 `scripts/dev-desktop.ps1` 是「改代码 → 看到结果」的入口。
一旦有人把它们改回打包链路、或去掉数据隔离/开发后端开关，这里先红：断言的是脚本
承诺的行为，不是它的实现写法。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_BACKEND = REPO_ROOT / "scripts" / "dev-backend.sh"
DEV_DESKTOP = REPO_ROOT / "scripts" / "dev-desktop.ps1"


def test_backend_dev_script_reloads_and_isolates_data() -> None:
    text = DEV_BACKEND.read_text(encoding="utf-8")

    # 改 Python 必须自动重载，否则开发循环又回到「重启应用」。
    assert "--reload" in text
    # 数据目录必须可隔离，否则开发动作会写进正式用户数据。
    assert "ZHIFAN_IPC_DATA_DIR" in text
    assert "ZHIFAN_DEV_DATA_DIR" in text
    # 端口可改，避免和已占用的服务打架。
    assert "ZHIFAN_DEV_PORT" in text
    # 缺解释器时要给出可执行的提示，而不是静默失败。
    assert "ZHIFAN_PYTHON_PATH" in text


def test_desktop_dev_script_points_window_at_the_dev_backend() -> None:
    text = DEV_DESKTOP.read_text(encoding="utf-8")

    # 桌面热开发模式的开关：没有它，窗口回去连 shell 拉起的子进程。
    assert "VITE_DEV_BACKEND_URL" in text
    # 本机 GNU 宿主链接不了这个 crate。
    assert "stable-x86_64-pc-windows-msvc" in text
    # beforeDevCommand 会另起一个 Vite，和 WSL 的 5173 抢端口。
    assert "beforeDevCommand" in text
    assert "tauri dev" in text


def test_desktop_dev_script_fails_when_dev_services_are_missing() -> None:
    text = DEV_DESKTOP.read_text(encoding="utf-8")

    # 服务没起来时必须明确报错并指出该启动什么，不能黑窗干等。
    assert "/health" in text
    assert "dev-backend.sh" in text
    assert "throw" in text
