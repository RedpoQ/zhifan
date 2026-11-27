# DSH Learning Profile 产品接线

[#194](https://github.com/RedpoQ/zhifan-learning/issues/194) 将 [#190](https://github.com/RedpoQ/zhifan-learning/issues/190) 的 Cordis 实验接入产品 DSH 适配器。长期方向见 [#142](https://github.com/RedpoQ/zhifan-learning/issues/142)，原始扩展机制实验见 [DSH_LEARNING_PROFILE_CORDIS_EXPERIMENT.md](DSH_LEARNING_PROFILE_CORDIS_EXPERIMENT.md)。

## 集成形状

- DSH 继续拥有 Agent Loop、模型调用、工具调度、运行期会话和压缩。
- 知返继续拥有教学路由、学习上下文选择、领域授权、run 终态和事务。
- `backend/app/services/agent/learning_profile.py` 生成静态 Profile Patch 和每 run 的 Skill 目录。四份教学 Skill 正文仍只存在于 `backend/app/services/agent/skills/`，没有第二套正文或目录。
- 每 run 只发布当前路由允许的 Skill，并校验 Skill ID 与版本。默认 Skill 根和监听关闭，`skill-office` 关闭。
- 唯一模型工具是 DSH 原生 `skill`。DSH run 的领域工具策略为空，MCP、shell、文件系统、网络和委派工具未接入。
- `session-log-deepseek` 与 `plugin-package-inventory-deepseek` 的请求贡献关闭。
- 一个受信任 Cordis 插件注册 Agent 作用域内的系统段落，并写入激活回执。适配器在 `initialize` 之后、`session/prompt` 之前核验回执；插件失败时不发模型请求。
- 适配器额外拒绝 Profile 之外的工具事件。这是纵深检测，不替代静态模块名册和每 run 目录边界，也不是 OS 安全沙箱。

## 真实运行证据

候选基线 `main@98881a14`。运行时使用官方 npm `@deepseek-ai/dsh@0.2.1-rc.5`，Node `v24.22.3`，Python `3.12.14`，Linux x86_64。实验在 loopback-only network namespace 中运行，模型端点是本地 fake Provider，输入与凭据均为合成值。

`run-05` 的三个真实 DSH 用例通过，结果为 `3 passed in 9.30s`。原始材料位于候选 worktree 的 `.logs/product-profile-run-05/`。

| 验证 | 状态 | 观测 |
| --- | --- | --- |
| 原 Cordis 扩展、作用域、Skills、取消、失败与回滚 | PASS | 原实验三个场景通过；SDK 关闭时取消信号触发，未提交部分 assistant 输出。 |
| 产品 `DshRuntime` + Learning Profile | PASS | 两个 `POST /v1/messages`；首轮只有 Skill 目录摘要，`skill` 调用后第二轮才出现完整正文。 |
| 实际模型工具面 | PASS | 两个请求的 `tools[]` 都只有 `skill`。 |
| 出站元数据 | PASS | 两个请求都没有 `dsh_session_log` 和 `dsh_plugin_packages`。 |
| 系统提示 | PASS | 请求含知返 persona、教学路由和 Cordis `Learning Profile` 段落；首轮不含所选 Skill 正文。 |
| 插件激活失败 | PASS | 真实 DSH `initialize` 仍可成功，但适配器因缺少回执在发 Prompt 前失败，模型请求数为 0。 |
| 每 run 目录与清理 | PASS | 只发布路由候选；run 结束后 per-run DSH home 被删除。 |
| 领域授权 | PASS | API 测试确认 DSH `tool_names` 与 `ToolPolicySnapshot.allowed_tools` 都为空；原生 `skill` 不属于领域写工具。 |

## 复跑

在候选 worktree 根目录运行。使用已经下载到实验 worktree 的锁定版 DSH，不安装或升级依赖。

```bash
unshare -Urn bash -c '
  ip link set lo up &&
  ZHIFAN_EXPERIMENT_DSH=/absolute/path/to/dsh \
  ZHIFAN_EXPERIMENT_OUTPUT="$PWD/.logs/product-profile-replay-01" \
  bash scripts/backend-python.sh -m pytest -o addopts= -vv \
    tests/test_dsh_learning_profile_experiment.py
'
```

每次使用新的 `ZHIFAN_EXPERIMENT_OUTPUT`。普通 pytest 默认跳过真实 DSH 用例，避免 CI 隐式下载或启动外部运行时。

## 边界与后续

- 本轮没有接 MCP，没有启用领域工具，没有调用真实付费模型，没有打包 DSH，没有修改正式数据库，没有删除 Native。
- Windows、正式分发产物、真实模型输出质量、长时间并发与完整桌面验收仍为 `NOT RUN`。
- Native 与 DSH 的领域工具能力尚未对齐，因此不删除 Native 或 `activate_skill`。重复实现删除必须等领域工具迁移、Windows 验收和能力对照完成后另行执行。
- 回滚可使用既有 `ZHIFAN_AGENT_RUNTIME=native` 选择 Native；DSH 配置回滚由移除 Profile Patch 的锁定版实验验证，代码回滚不触碰用户数据。
