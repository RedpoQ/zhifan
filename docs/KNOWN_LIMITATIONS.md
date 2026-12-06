# v0.1-alpha 已知限制

本文件保留 v0.1-alpha 的历史限制；不代表当前 main 全部行为或可下载资产已核实。当前事实见 [CURRENT_PRODUCT_SCOPE.md](CURRENT_PRODUCT_SCOPE.md)，新产品范围见 [PRD.md](PRD.md)。

## 产品范围

- 本地单用户工具
- 不支持云同步
- 不支持多用户、账号、团队、会员
- 不是生产级隐私/权限系统
- 不提供权限隔离、审计日志、企业合规能力

## 文件解析

- 支持 PDF / DOCX / Markdown / PPTX 的基础文本导入
- 不支持 OCR 或扫描版 PDF 识别
- 不支持旧版 `.ppt`
- 不保证所有 PDF / PPTX 的解析质量
- 复杂版式、表格、公式、图片文字、页眉页脚可能解析不完整

## AI 与模型

- LLM 题目生成通过 OpenAI-compatible provider 接入
- DeepSeek / MiMo 是当前公开测试配置目标
- MiMo 当前按 OpenAI-compatible 接入，不宣称 Anthropic Messages 支持
- 没有可用模型（未配置 / 未选中 / 无凭据）时**不生成任何题目**：出题、AI 任务与资料问答返回统一的
  `MODEL_NOT_CONFIGURED` 引导（只见一处文案），不会回退成本地规则题（见
  `docs/decisions/ADR-model-is-required.md`）；阅读、笔记、资料解析与基础主动回忆不受影响
- 当前不保证题目质量稳定，也不保证适配所有 OpenAI-compatible provider

## 学习调度

- 多题型练习流已可用，但仍是 alpha 质量
- 动态调题 / 学习调度算法仍是后续版本
- 复习队列是 WeaknessItem 驱动的基础入口，不是成熟 FSRS
- 不支持跨文档知识网络或复杂知识图谱

## 数据与安全

- 数据默认保存在本地
- Desktop API Key 保存在用户本机 `~/.zhifan/secrets.json`：Windows 使用 DPAPI（CurrentUser）绑定当前 Windows 用户加密；其他平台为 0600 权限的独立文件，属于权限保护而非加密。普通配置 `config.json` 不保存明文 Key。
- 配置与凭据放哪个目录只由 `backend/app/services/config_dir.py` 决定：唯一候选是 `~/.zhifan`。启动环境里缺 `HOME`/`USERPROFILE` 时，它向操作系统问当前用户的 Profile 目录（Windows `SHGetKnownFolderPath(FOLDERID_Profile)`），所以同一个用户两次启动永远落在同一根；不回退到 app data 或临时目录（那会变成第二份配置）。两者都问不到时进程照常启动、能回答 `/health`，但配置写入以 `ConfigDirUnavailable` 具名失败，不猜别处。同一状态下**带凭据**的 Provider 删除或显式清除凭据在改库之前就以 `SOURCE_UNAVAILABLE` 拒绝（不会出现“删除成功、凭据文件还留在盘上”）；无凭据的 Provider 照常删除/清除（本来就没有文件要删，也不猜目录、不创建存储）；未知 ID 仍是 `RESOURCE_NOT_FOUND`；列表等读取照常返回。
- 旧版 `config.json` 中的明文 Key 会在启动/读取时迁移；迁移失败会保留旧文件与旧 Key，不静默丢失。
- 仍不是生产级密钥保险箱：同一 Windows 用户下的恶意进程可能以该用户身份解密凭据；备份/导出默认不应包含 `secrets.json`。
- 测试者不要把真实 API Key、私人资料、日志或本机配置提交到仓库或 issue

## 当前不做

- OCR
- 多文档学习主路径
- 向量数据库 / RAG
- FSRS
- 云同步 / 登录 / 团队 / 会员
- 新模型供应商接入
- 复杂安装器
