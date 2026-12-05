#!/usr/bin/env bash
# 后端开发服务：改 Python 立即生效（uvicorn --reload），数据写在独立开发目录。
#
#   scripts/dev-backend.sh              # 127.0.0.1:8010，数据在 ~/.cache/zhifan/dev-data
#   ZHIFAN_DEV_PORT=8123 scripts/dev-backend.sh
#   ZHIFAN_DEV_DATA_DIR=/tmp/x scripts/dev-backend.sh
#
# 和正式包的区别只有两处：数据目录隔离、自动重载。业务契约、路由、校验全部相同。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
PORT="${ZHIFAN_DEV_PORT:-8010}"
DATA_DIR="${ZHIFAN_DEV_DATA_DIR:-$HOME/.cache/zhifan/dev-data}"

resolve_python() {
    if [[ -n "${ZHIFAN_PYTHON_PATH:-}" ]]; then
        printf '%s' "$ZHIFAN_PYTHON_PATH"
        return 0
    fi
    if [[ -x "$BACKEND_DIR/.venv/bin/python" ]]; then
        printf '%s' "$BACKEND_DIR/.venv/bin/python"
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        command -v python3
        return 0
    fi
    echo "找不到后端 Python：设置 ZHIFAN_PYTHON_PATH，或在 backend/.venv 建虚拟环境" >&2
    return 1
}

PYTHON="$(resolve_python)"
mkdir -p "$DATA_DIR"

echo "[dev-backend] python=$PYTHON"
echo "[dev-backend] 数据目录=$DATA_DIR（正式用户数据不受影响）"
echo "[dev-backend] http://127.0.0.1:$PORT（改 Python 自动重载）"

cd "$BACKEND_DIR"
exec env ZHIFAN_IPC_DATA_DIR="$DATA_DIR" \
    "$PYTHON" -m uvicorn app.main:app \
    --app-dir "$BACKEND_DIR" \
    --host 127.0.0.1 \
    --port "$PORT" \
    --reload
