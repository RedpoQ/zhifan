# LLM 本地 Smoke Test

## 1. 测试目标

本测试用于在开发者本机手动验证题目生成链路的 LLM 配置门控、规则法 fallback 和真实 DeepSeek 出题路径。

覆盖范围：

- 禁用 LLM 时，即使本机 shell 存在 key，也必须回退规则法。
- 缺少 key 时，LLM enabled/default 状态下必须回退规则法。
- 临时配置真实 key 时，可以触发一次真实 LLM 出题。
- DeepSeek 调用失败时，后端不得返回 API 500，必须回退规则法。
- LLM 成功题目的 `type` 必须是 canonical 类型之一：`concept_recall`、`understanding`、`application`、`judgment`、`single_choice`。

## 2. 安全边界

- 本测试只允许本地手动执行。
- 本测试不进入 CI。
- 本测试不要求把真实 API key 发给任何 agent。
- 本测试不允许把真实 API key 写入仓库、`.env`、文档、日志、截图或 issue。
- 本测试不允许打印 API key。
- 本测试不修改 API response shape。
- 本测试不修改数据库 schema。
- 本测试不修改 frontend。
- 本测试不新增依赖。

## 3. 不允许提交真实 key

真实 key 只能临时存在于当前 PowerShell 进程环境变量中。禁止提交以下内容：

- 真实 DeepSeek API key
- `.env`
- 包含真实 key 的终端日志
- 包含真实 key 的截图
- 包含真实 key 的测试输出

文档中的 key 示例只能使用占位符：

```powershell
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
```

## 4. PowerShell 临时设置环境变量

在当前 PowerShell 窗口中临时启用 LLM：

```powershell
cd D:\zhifan-wt\llm
$env:ZHIFAN_LLM_ENABLED = "true"
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
```

该设置只影响当前 PowerShell 进程及其子进程。不要写入 `.env`、PowerShell profile 或系统环境变量。

## 5. 禁用 LLM 测试步骤

目标：确认 `ZHIFAN_LLM_ENABLED=false` 时，即使 shell 中有 key，也不会真实调用 DeepSeek，并回退规则法。

步骤：

```powershell
cd D:\zhifan-wt\llm\backend
$env:ZHIFAN_LLM_ENABLED = "false"
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_question_service.py tests/test_questions_api.py -q
```

预期：

- 测试通过。
- 内部 strategy 为 `fallback_not_configured` 的覆盖继续成立。
- 不发生真实 DeepSeek 网络调用。
- 题目仍由规则法生成。

## 6. 缺 key fallback 测试步骤

目标：确认未设置 `DEEPSEEK_API_KEY` 时，即使 `ZHIFAN_LLM_ENABLED=true` 或未设置，也会回退规则法。

步骤：

```powershell
cd D:\zhifan-wt\llm\backend
$env:ZHIFAN_LLM_ENABLED = "true"
Remove-Item Env:\DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_service.py tests/test_questions_api.py -q
```

也可以验证默认 enabled 但缺 key：

```powershell
cd D:\zhifan-wt\llm\backend
Remove-Item Env:\ZHIFAN_LLM_ENABLED -ErrorAction SilentlyContinue
Remove-Item Env:\DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_llm_client.py tests/test_question_service.py tests/test_questions_api.py -q
```

预期：

- 测试通过。
- `create_llm_client_from_env()` 返回 `NotConfiguredLLMClient`。
- 题目生成回退规则法。
- 不发生真实 DeepSeek 网络调用。

## 7. 真实 key smoke test 步骤

目标：在本地 shell 临时配置真实 key，触发一次真实 LLM 出题，并确认结果不是规则法默认题。

前提：

- 只在本地手动执行。
- 不在 CI 执行。
- 不提交真实 key。
- 不把终端输出中任何敏感内容贴到仓库。

步骤：

```powershell
cd D:\zhifan-wt\llm\backend
$env:ZHIFAN_LLM_ENABLED = "true"
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
D:\zhifan\backend\.venv\Scripts\python.exe scripts\smoke_llm_question_generation.py --confirm-real-llm-call
```

预期：

- 脚本输出 `strategy: llm_generated`。
- 至少生成 1 道题。
- 题干不是规则法默认的 `请回忆...` 模板题。
- 每道题的 `type` 都属于 canonical 类型：
  - `concept_recall`
  - `understanding`
  - `application`
  - `judgment`
  - `single_choice`
- 输出不包含 API key。
- 临时 SQLite 数据库位于系统临时目录，脚本结束后自动清理。

## 8. 失败 fallback 测试步骤

目标：确认错误 key 或临时断网不会导致 API 500，并会 fallback 到规则法。

错误 key service 级验证：将下面占位符在本地 shell 中临时替换为一个错误 key，不要写入任何文件。

```powershell
cd D:\zhifan-wt\llm\backend
$env:ZHIFAN_LLM_ENABLED = "true"
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
D:\zhifan\backend\.venv\Scripts\python.exe scripts\smoke_llm_question_generation.py --confirm-real-llm-call --expect-fallback
```

预期：

- 脚本退出码为 0。
- 输出显示 `strategy: fallback_llm_failed` 或等价 fallback strategy。
- 至少生成 1 道规则法题目。
- 不输出 API key。

API 层 fallback 验证：

```powershell
cd D:\zhifan-wt\llm\backend
$env:ZHIFAN_LLM_ENABLED = "true"
$env:DEEPSEEK_API_KEY = "<your-deepseek-api-key>"
D:\zhifan\backend\.venv\Scripts\python.exe -m pytest tests/test_questions_api.py -q
```

预期：

- 测试通过。
- API response shape 不包含 `strategy`、`llmStatus`、`source`、`provider`。
- LLM 不可用时仍返回规则法题目，不出现 API 500。

## 9. 如何确认没有 key 泄露

运行：

```powershell
cd D:\zhifan-wt\llm
git status --short
git diff --stat
git diff
rg "sk-|DEEPSEEK_API_KEY=.*[A-Za-z0-9]" docs backend -g "!docs/LLM_SMOKE_TEST.md"
```

检查要求：

- `git diff` 中不能出现真实 key。
- `docs/LLM_SMOKE_TEST.md` 里只能出现占位符 `<your-deepseek-api-key>`。
- 除本文件的占位符示例外，仓库不应出现 `DEEPSEEK_API_KEY=` 后跟真实值。
- 不提交 `.env` 或任何本地日志。

## 10. 如何清理环境变量

当前 PowerShell 窗口中清理：

```powershell
Remove-Item Env:\DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
Remove-Item Env:\ZHIFAN_LLM_ENABLED -ErrorAction SilentlyContinue
```

确认：

```powershell
Get-ChildItem Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
Get-ChildItem Env:ZHIFAN_LLM_ENABLED -ErrorAction SilentlyContinue
```

如果没有输出，说明当前 shell 中已清理。

## 11. 验收标准

- 禁用 LLM 时回退规则法，且不调用 DeepSeek。
- 缺 key 时回退规则法，且不调用 DeepSeek。
- 配置真实 key 时，手动 smoke 可以得到 `llm_generated`。
- LLM 生成题目不是规则法默认模板题。
- LLM 生成题目 `type` 全部为 canonical 类型。
- 错误 key 或断网时不会导致 API 500。
- 错误 key 或断网时会 fallback 到规则法。
- 真实 key 没有写入文件、文档、日志或测试输出。
- 本测试不进入 CI。

## 12. 常见失败原因

- 当前 PowerShell 没有设置 `DEEPSEEK_API_KEY`。
- `ZHIFAN_LLM_ENABLED=false` 导致真实 smoke 仍然回退规则法。
- key 已失效或权限不足。
- 本地网络无法访问 DeepSeek API。
- DeepSeek 响应不是 JSON 或没有返回 `questions` 数组。
- LLM 返回题目为空，后端按 `parse_failed` 回退规则法。
- 本地虚拟环境路径不正确。
- 从仓库根目录运行了脚本，但脚本路径按 `backend` 工作目录书写。

## 13. 本测试不进入 CI

真实 LLM smoke test 依赖外部网络、真实 key、模型服务状态和调用额度，不能作为 CI gate。

CI 只保留 mock-first 和 fallback 自动化测试：

- env gate
- `NotConfiguredLLMClient`
- `DeepSeekClient` 构造选择
- `QuestionLLMService` fake client
- API response shape 不暴露内部 LLM metadata
- LLM 失败 fallback 到规则法

真实 key smoke test 只作为本地发布前或手动联调检查。
