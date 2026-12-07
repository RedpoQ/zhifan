# 手动验证模型出题

在「设置 → AI 与模型」保存并选中要验证的 provider。脚本从当前数据目录读取 provider 配置，在临时数据库写入样例学习单元，并在终端输出生成的题目。运行可能产生一次计费的模型请求。

在知返仓库根目录运行以下命令。

```bash
bash scripts/backend-python.sh scripts/smoke_llm_question_generation.py --confirm-real-llm-call
```

成功时输出 `strategy: llm_generated`、题目数量和题干，退出码为 0。没有可用模型时输出 `model_unavailable_reason` 和设置提示，退出码为 2。

缺少模型的 API 行为可用空数据目录验证。出题入口应返回 HTTP 503，错误码为 `MODEL_NOT_CONFIGURED`，`detail` 提供 `reason` 和 `settingsPath`。参见 [API 契约](API_CONTRACT.md)。
