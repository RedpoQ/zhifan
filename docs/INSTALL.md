# 安装与运行

知返目前处于 early alpha。下面两种方式任选其一。

## 方式一：Windows 便携版（v0.1-alpha，早于当前主线）

当前唯一公开 Release 是 [`v0.1-alpha`](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha)，包含一个 Windows x64 便携包：

[下载 `zhifan-v0.1-alpha-windows-x64-portable.zip`](https://github.com/RedpoQ/zhifan/releases/download/v0.1-alpha/zhifan-v0.1-alpha-windows-x64-portable.zip)

1. 下载并解压 zip 文件。
2. 运行 `zhifan-desktop.exe`。
3. 在「资料」中导入一份 PDF、DOCX、PPTX 或 Markdown 文件。
4. 用仓库里的 [active-recall-mini.md](examples/active-recall-mini.md) 先试一次。

这个安装包早于当前主线源码，是早期 alpha 构建。没有 Linux 或 macOS 安装包，也没有安装器。Windows 可能显示 SmartScreen 未知发布者提示，因为当前安装包没有代码签名。

## 方式二：从源码运行（当前主线）

需要 Python 3.12、Node.js 24。桌面窗口开发还需要 Go 1.27.3、GTK 4 和 WebKitGTK 6。

```bash
git clone https://github.com/RedpoQ/zhifan.git
cd zhifan
```

然后设置 `backend/.venv`，启动后端和前端：

```bash
python_version="$(cat backend/.python-version)"
python_home="$(mise where "python@$python_version")" || exit 1
"$python_home/bin/python" -m venv backend/.venv
backend/.venv/bin/python -m pip install -e './backend[dev]'

bash scripts/dev-backend.sh
cd frontend && npm install && npm run dev
```

浏览器开发地址默认是 `http://127.0.0.1:5173`。Linux 桌面开发窗口可以运行：

```bash
cd desktop && ZHIFAN_HOST_MODE=dev go tool mygo dev
```
