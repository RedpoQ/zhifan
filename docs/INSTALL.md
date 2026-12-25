# 安装与运行

知返目前处于 early alpha。下面两种方式任选其一。

## 方式一：Windows 便携版（v0.1-alpha，早于当前主线）

当前唯一公开 Release 是 [`v0.1-alpha`](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha)，包含一个 Windows x64 便携包：

[下载 `zhifan-v0.1-alpha-windows-x64-portable.zip`](https://github.com/RedpoQ/zhifan/releases/download/v0.1-alpha/zhifan-v0.1-alpha-windows-x64-portable.zip)

SHA256：

```text
3934AA3464C115B99F322A86AE636E4DA3C5B06BDFD6C297A554AF887A12C7AA
```

1. 下载并解压 zip 文件，核对上面的 SHA256。
2. 运行 `zhifan-desktop.exe`。
3. 在「资料」中导入一份 PDF、DOCX、PPTX 或 Markdown 文件。
4. 用仓库里的 [active-recall-mini.md](examples/active-recall-mini.md) 先试一次。

这个安装包早于当前主线源码，是早期 alpha 构建。没有 Linux 或 macOS 安装包，也没有安装器。Windows 可能显示 SmartScreen 未知发布者提示，因为当前安装包没有代码签名。

## 方式二：从源码运行（当前主线）

需要 Python 3.12 和 Node.js 24。下面的命令都在仓库根目录执行。

设置 `backend/.venv`：

```bash
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install -e ./backend
```

如果本机用 `mise` 管理 Python，也可以用仓库里的版本：

```bash
python_version="$(cat backend/.python-version)"
python_home="$(mise where "python@$python_version")" || exit 1
"$python_home/bin/python" -m venv backend/.venv
backend/.venv/bin/python -m pip install -e ./backend
```

启动后端和前端需要两个终端。

终端 A，启动后端（默认 `http://127.0.0.1:8010`，数据目录 `~/.cache/zhifan/dev-data`）：

```bash
bash scripts/dev-backend.sh
```

终端 B，启动前端（`http://127.0.0.1:5173`，`/api` 代理到 8010）：

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 `http://127.0.0.1:5173`。需要改端口或数据目录时，可以设置 `ZHIFAN_DEV_PORT` 和 `ZHIFAN_DEV_DATA_DIR`。

Linux 桌面开发窗口需要 Go 1.27.3、GTK 4 和 WebKitGTK 6，在仓库根目录运行：

```bash
cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev
```
