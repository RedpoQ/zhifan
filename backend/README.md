# 知返后端

FastAPI + SQLite 后端，服务于知返桌面端和浏览器开发模式。

## 环境

- Python 版本见 `backend/.python-version`
- 依赖与 dev extra 见 `backend/pyproject.toml`

## 安装

```bash
python_version="$(cat backend/.python-version)"
python_home="$(mise where "python@$python_version")" || exit 1
"$python_home/bin/python" -m venv backend/.venv
backend/.venv/bin/python -m pip install -e './backend[dev]'
```

## 启动

从仓库根目录运行：

```bash
bash scripts/dev-backend.sh
```

后端默认监听 `127.0.0.1:8010`。开发数据目录是 `~/.cache/zhifan/dev-data`。

## 模型边界

资料导入、解析、阅读、笔记、历史和复习调度不调用模型。题目生成、AI 学习任务、资料问答、讲解和反馈需要已配置的模型提供商。

没有可用模型时，模型能力返回 HTTP 503 `MODEL_NOT_CONFIGURED`，并给出设置引导，不生成伪题或伪反馈。
