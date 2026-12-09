"""开发反馈循环入口脚本的契约。

`scripts/dev-backend.sh` 与 `desktop/scripts/dev.ps1` 是「改代码 → 看到结果」的入口。
一旦有人把它们改回打包链路、或去掉数据隔离/开发后端开关，这里先红：断言的是脚本
承诺的行为，不是它的实现写法。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_BACKEND = REPO_ROOT / "scripts" / "dev-backend.sh"
DEV_DESKTOP = REPO_ROOT / "desktop" / "scripts" / "dev.ps1"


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


def test_desktop_dev_script_runs_the_official_go_dev_loop() -> None:
    text = DEV_DESKTOP.read_text(encoding="utf-8")

    # 重建/重启由官方 dev loop 拥有；脚本自己再实现一遍就是第二套生命周期。
    assert "@('tool', 'mygo', 'dev')" in text
    # 开发态必须显式声明：宿主默认按发布态启动（config.go），漏掉这句窗口就去
    # 找内置前端而不是 Vite。
    assert "ZHIFAN_HOST_MODE=dev" in text
    # 已有 Vite 在跑时不能再起一个（端口会打架），所以留出跳过开关。
    assert "-skip-dev-command" in text
    # Go 工具链在 WSL，脚本必须把仓库映射回 WSL 路径才找得到它。
    assert ".localhost" in text
    assert "wsl.exe" in text


def test_desktop_dev_script_fails_when_the_repository_cannot_be_mapped() -> None:
    text = DEV_DESKTOP.read_text(encoding="utf-8")

    # 映射不出来时必须明确报错并指出怎么跑，不能静默起一个错路径的窗口。
    assert "cannot map" in text
    assert "throw" in text
