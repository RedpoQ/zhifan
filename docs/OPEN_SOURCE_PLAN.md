状态：DRAFT（方案与文案草稿，不是验收或实现依据）

# 知返开源方案

决定摘要：

| 项 | 结论 | 状态 |
| --- | --- | --- |
| 新公开开发仓 | `RedpoQ/zhifan`（源码、Issue、PR、Release 都放这里） | 已改名并落地门面/许可证/模板；源码迁移未做 |
| 许可证 | FSL-1.1-ALv2（source-available，非 OSI 开源） | 已放入 `zhifan` 仓 `LICENSE` |
| 本次范围 | 改门面与流程，不迁移环境、不改仓库可见性 | 已执行 |
| 官网 | `https://zhifan.redpoq.de5.net`，首屏与 `#activate` 文案调整 | 已改源码，待部署 |
| 主仓 `zhifan-learning` | 暂时保持私有，等迁移 | 未动 |

---

## 1 许可证

你的要求：别人可以 fork，但不准拿源码改完卖钱。

| 候选 | 允许 fork 修改 | 能否拿去卖钱 | 是否 OSI 开源 | 结论 |
| --- | --- | --- | --- | --- |
| MIT / Apache-2.0 | 可以 | 可以 | 是 | 不符合 |
| AGPL-3.0（现有 `LICENSE`） | 可以 | 可以（只要开源） | 是 | 不符合"不准卖钱" |
| BSL 1.1 | 可以 | 每条 Additional Use Grant 自定 | 否 | 可定制，但没有统一标准件，每份都是新许可证 |
| **FSL-1.1-ALv2** | 可以 | 禁止 Competing Use（替换本产品的商业产品/服务）；其余商用允许 | 否 | **推荐** |
| PolyForm Noncommercial | 可以 | 禁止一切商业用途 | 否 | 太严，连公司内试用都卡 |

FSL 的事实：FSL 是 Fair Source 许可证，`Permitted Purpose` 是除 `Competing Use` 外的任何用途；`Competing Use` 指把软件用于替代本产品的商业产品或服务；每个版本发布满 2 年后转为 Apache-2.0（ALv2 变体）或 MIT（MIT 变体）。变体选 `FSL-1.1-ALv2`，带专利授权。

必须接受的代价，写文案时不能回避：

- 这不是 OSI 开源许可证，GitHub 许可证徽标显示 `Other`，没有 "open source" 徽章。
- 对外只能自称 **source-available / Fair Source**，不能写 "open source"。
- 部分要求 OSI 许可证的列表和社区不会收录。
- 现有的 `zhifan-learning/LICENSE` 是 AGPL-3.0，与你的要求相反，迁移时一并替换（见 §2 待办）。

落地方式：`LICENSE` 放 FSL 全文（把 `${year}` 改成 2026，`${licensor name}` 改成 RedpoQ），`NOTICE.md` 指向 `LICENSE`，README 单列一节解释"可以做什么、不能做什么、两年后转什么"。本方案不是法律意见，如果将来要融资或维权，找律师过一遍。

---

## 2 仓库布局与迁移前置条件（本次不做）

- `RedpoQ/zhifan`：唯一公开开发仓。源码、Issue、PR、Release、Discussions（暂不开）。
- `RedpoQ/zhifan-learning`：私有主仓，暂时保留。
- 官网：门面，下载按钮全部指向 `zhifan/releases`。

迁移前必须做、现在先不动的事：

1. 全历史扫描密钥与私人资料（gitleaks / trufflehog），不能只看 HEAD。
2. 处理 `data/`、`.logs/`、`experiments/`、`promo-video-v2/` 等不该进公开仓的目录。
3. 决定 git 历史：保留历史（需要清理）还是用一次 initial commit。
4. 迁移环境、CI、自托管 runner（环境类，本次不做）。
5. 替换 `LICENSE` 为 FSL，同步改主仓 README 里的许可证描述。
6. 把 README 里"源码在本仓"的说法从"迁移中"改为正式链接（过渡版先不放）。

---

## 3 定位句（README、官网首屏、GitHub About 三处共用同一句）

推荐版：

> 知返是本地优先的 AI 学习 Agent 工作台：不替你答，先让你试一步，再按卡点讲解、隔天提醒复习；资料、笔记和进度默认留在自己电脑上。

备选版（更偏自学人群）：

> 给自学教材和课程的人：知返把一份资料拆成「先试答 → 看卡点 → 隔天复习」，数据留在本地，模型自己选。

三处一致要求：GitHub About、`website/src/App.tsx` 的 `meta description` 与 `og:description`、README 首行定位句，字面相同或只差语气词。

---

## 4 `zhifan/README.md` 全文草稿

> 迁移完成后再发布这一版；源码迁入之前，把 §仓库关系 那两行换成过渡说明。

```markdown
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="design/brand/zhifan-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="design/brand/zhifan-banner-light.svg" />
    <img alt="Zhifan 知返" src="design/brand/zhifan-banner-light.svg" width="100%" />
  </picture>
</p>

# 知返 / Zhifan

![license: FSL-1.1-ALv2](https://img.shields.io/badge/license-FSL--1.1--ALv2-orange)
![status: alpha](https://img.shields.io/badge/status-early%20alpha-yellow)
![platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-blue)

**知返是本地优先的 AI 学习 Agent 工作台：不替你答，先让你试一步，再按卡点讲解、隔天提醒复习；资料、笔记和进度默认留在自己电脑上。**

[官网](https://zhifan.redpoq.de5.net) · [下载 v0.1-alpha](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha) · [反馈问题](https://github.com/RedpoQ/zhifan/issues) · [已知限制](docs/KNOWN_LIMITATIONS.md) · [隐私说明](docs/PRIVACY.md)

## 现在能做什么

- 导入 PDF / Markdown / PPTX / DOCX，理出学习地图
- 不填 Key 也能用：阅读、笔记、自测练习、复习调度
- 接 OpenAI 兼容 API Key 或本机 Ollama / LM Studio 后：Agent 出题、点评、图解
- Windows 64 位便携包，解压即用，不装 Python 或 Node

## 30 秒上手

1. 到 [v0.1-alpha Release](https://github.com/RedpoQ/zhifan/releases/tag/v0.1-alpha) 的 Assets 下载 `zhifan-v0.1-alpha-windows-x64-portable.zip`。
2. 校验 SHA256：`3934AA3464C115B99F322A86AE636E4DA3C5B06BDFD6C297A554AF887A12C7AA`，不一致不要运行。
3. 解压，运行 `zhifan-desktop.exe`。
4. 拖进官网首页的 1 页样例《沉没成本与机会成本》先试一轮，不用先找自己的书。

Windows Defender 或 SmartScreen 会提示"未知发布者"，因为当前安装包还没有代码签名。点"更多信息 → 仍要运行"；如果校验值对不上，不要运行。

## 现状与边界（不夸大）

- 早期 alpha，仅支持 Windows 64 位，UI 和交互仍在打磨。
- 官网展示的新版工作台、多轮陪学和按需互动图解还在内测，不都在 v0.1-alpha 里。
- 文档解析、题目质量可能不稳定，长文档与复杂 DOCX/PPTX 较慢。
- 不做通用 RAG 聊天、云协作 / 账号同步、通用 Agent 平台或云题库。
- 详见 [Known Limitations](docs/KNOWN_LIMITATIONS.md) 与 [Privacy](docs/PRIVACY.md)。

## 反馈与贡献

- 提 issue 前先搜重复项；bug / 桌面启动 / 导入与学习地图 / 功能建议四类模板见 [Issues](https://github.com/RedpoQ/zhifan/issues/new/choose)。
- 不要粘贴 API Key、Token、私人资料全文；截图和日志先脱敏。
- 贡献流程、分支与验证要求见 [CONTRIBUTING.md](CONTRIBUTING.md)。
- 找第一次贡献的题，按 [`good first issue`](https://github.com/RedpoQ/zhifan/labels/good%20first%20issue) 标签看。

## 仓库关系

- 本仓库是公开开发仓：源码、Issue、PR、Release 都在这里。
- 官网：<https://zhifan.redpoq.de5.net>
- `RedpoQ/zhifan-learning` 是私有历史主仓，不对外。

## 许可证

本项目按 **Functional Source License 1.1（FSL-1.1-ALv2）** 发布，不是 OSI 开源许可证：

- 可以读、修改、fork、自用、非竞争性商用。
- 不能拿它做替代本产品的商业产品或服务。
- 每个版本发布满两年后转为 Apache-2.0。

完整条款见 [LICENSE](LICENSE)；第三方依赖、字体、图标与示例资料沿用各自许可证。
```

---

## 5 其他文件的改动清单与草稿

### 5.1 `NOTICE.md`（替换现有内容）

```markdown
# Notice

知返由 RedpoQ 及社区贡献者维护。

本仓库是知返的公开开发仓，源码、Issue、PR 与二进制 alpha 发布都放在这里。
许可证见 `LICENSE`（Functional Source License 1.1，FSL-1.1-ALv2）。
这不是 OSI 开源许可证：允许 fork 与修改，禁止替代本产品的竞争性商业使用，
每个版本发布满两年后转为 Apache-2.0。

第三方依赖、字体、图标、图片与示例资料可能适用各自的许可证，以原始许可证为准。
使用远程模型时，相关内容可能发送给你配置的模型服务商；不要在公开内容中提交凭据或私人资料。
```

同时删除现有 `NOTICE.md` 里的两句话："No open-source license is granted for the private source code." 和 "Source code is not included in this repository."，它们和"公开开发仓"直接冲突。

### 5.2 `CONTRIBUTING.md`（新增，开发仓版）

```markdown
# Contributing to Zhifan

感谢参与知返。

## 先讨论，再实现

大的功能、架构调整或用户体验变化，先开 Issue 说明问题、目标用户、预期行为和验证方式，等维护者确认方向。小型文档修正、可复现的缺陷修复和测试补充可以直接提 PR。

## 提交 Issue

先搜已有 Issue，提供：版本或提交、操作系统与启动方式、最小复现步骤、期望行为与实际行为、脱敏后的日志和截图。不要粘贴 API Key、Token 或私人资料。

## 提交 Pull Request

1. 从最新 `main` 建分支。
2. 一个 PR 只解决一个清晰问题，关联 Issue，写清包含和明确不包含的内容。
3. 按 [docs/README.md](docs/README.md) 找到相关约定；提交前运行与改动面相关的验证，并粘贴真实结果，未执行的写 `NOT RUN`。
4. 等待 CI 和维护者审查，不要直接推 `main`。

## 许可证与贡献

本项目按 Functional Source License 1.1（FSL-1.1-ALv2）发布。
提交贡献即表示你有权提交这些内容，并同意在 `LICENSE` 条款下提供。
```

（迁移后把源码仓的 `AGENTS.md`、`docs/ARCHITECTURE_CONTRACT.md`、`docs/TEST_GATE.md` 一并迁入，再把这里第 3 条的链接改成真实路径。）

### 5.3 `.github/PULL_REQUEST_TEMPLATE.md`（新增）

```markdown
## 解决什么问题

关联 Issue：#

## 改动范围

包含什么，明确不包含什么。

## 验证

粘贴真实运行的命令和结果；未执行的写 NOT RUN。

- [ ] 定向测试
- [ ] 相关桌面 / 浏览器验收（如适用）
- [ ] 文档或类型检查

## 风险与后续工作

兼容性、平台边界与后续 Issue。
```

### 5.4 Issue 模板

现有 4 个模板（`bug_report.yml`、`desktop_startup_issue.yml`、`import_learning_map_issue.yml`、`feature_request.yml`）保留，只改三处：

1. 全部文案从英文改成中文（与 README、官网口径一致）。
2. `config.yml` 的 `contact_links` 增加：官网与 30 秒上手、下载页、已知限制。
3. 每个模板的 `labels` 与 §5.5 标签表对齐；`bug_report.yml` 加一个"是否已脱敏"必勾（现有已有 `sensitive_check`，保留）。

### 5.5 标签与 triage 规则

| 标签 | 用途 |
| --- | --- |
| `bug` / `enhancement` | 已确认的缺陷或需求 |
| `needs-repro` | 缺版本、步骤或样例，等提交者补 |
| `confirmed` | 维护者已复现 |
| `fixed-pending-verify` | 已修，等待提交者验证 |
| `good first issue` | 可独立完成的小题 |
| `docs` | 文档与文案 |

triage 规则（写给维护者）：

- 新 Issue 48 小时内打至少一个标签并回复一次；不能复现就加 `needs-repro`，14 天没回应关闭。
- 只有 `confirmed` 的问题才进实现；重复的直接标 `duplicate` 并链接原 Issue。
- 修复发布后改 `fixed-pending-verify`，提交者确认再关。
- 关闭时说明原因，不静默关闭。

### 5.6 仓库设置

- About：定位句 + 官网链接 + 现有 topics（保留）。
- 打开 Private vulnerability reporting（GitHub Security 页面），`SECURITY.md` 补一句"请走 Security Advisories 私下报告"。
- Discussions 暂不开，issue 够用。
- 许可证文件放好后，GitHub 许可证徽标会显示 `Other`，此属预期。

---

## 6 官网改法（`website/src/App.tsx`）

1. 首屏副标题（`<h1>` 下那段）改为定位句，与 §3 一致；`meta description` 与 `og:description` 同步。
2. `#activate` 第 1 步补两句："会弹 SmartScreen 未知发布者提示，因为包还没签名；点更多信息 → 仍要运行。SHA256 见 Release 说明。"
3. `#activate` 下方加一行小字链接：反馈问题、已知限制。
4. 页脚（或 FAQ 末尾）加许可证说明：FSL-1.1-ALv2，非 OSI 开源，允许 fork 与修改、禁止竞争性商业售卖、两年后转 Apache-2.0。
5. FAQ 中"If 收费 / 开源吗"类问题补一条：源码与许可证现状。
6. 保持现有的"无 Cookie 跟踪"声明，别加埋点。

---

## 7 发布与漏斗

漏斗五级，当前每级缺什么：

| 级 | 现状 | 缺口 |
| --- | --- | --- |
| 看到 | 官网 + 反馈仓 | 没有对外发布；仓库 0 star、无 issue 记录 |
| 打开官网 | 首屏已有定位 | 首屏没有"给谁"；下载按钮埋在 `#activate` 之前要滚很长 |
| 下载 | Release 有 Windows zip | 未签名提示没在下载处解释；README 首屏是空的 |
| 第一次成功 | 有 1 页样例 + 无需 Key | README 没把"30 秒试用"写出来 |
| 反馈与留下 | 4 个 issue 模板 | 没有 triage 规则、响应承诺和 good first issue |

渠道按受众排优先级：

1. 中文自学 / 效率社群（小红书、B 站、即刻、V2EX、少数派）：受众是学生和自学者，会问"这跟直接问 ChatGPT 有什么区别"。
2. GitHub：靠 topics、README、release 说明、issue 里真实讨论积累。
3. Show HN / Product Hunt：要求"能跑能试、作者在场"；Windows-only 会让大部分访客试不了，排在最后，且发布当天要在正文里写明平台限制。

发布日清单：

- [ ] 首屏、README、About 三处定位句一致
- [ ] LICENSE 放好，NOTICE 与 README 口径一致
- [ ] Release 说明带 SHA256、平台限制和 1 页样例链接
- [ ] issue 模板与标签就绪
- [ ] 准备 3 张真实截图（不是示意图）与 1 段 30 秒演示
- [ ] 写一条"你自己怎么用它学一样东西"的真实记录
- [ ] 选一个渠道主发，其余转发；发布后 24 小时回完首轮问题

度量（不埋 Cookie）：Release 下载计数、issue 数量与质量、复访的 issue 作者、star 只当结果不当目标。社会证明只用真实材料：真实 issue 与修复记录、脱敏后的用户反馈、样例文档试用记录；不放假人数、不造"已有 X 人使用"。

---

## 8 待你确认或执行

- [x] 许可证选定：`FSL-1.1-ALv2`
- [x] 接受"不能自称开源、GitHub 显示 Other"这条代价
- [ ] 源码迁移方式与时间（保留 git 历史还是 initial commit）
- [ ] 迁移前密钥扫描
- [ ] 主仓 `zhifan-learning` 的 AGPL 何时同步换成 FSL
- [ ] 官网部署（源码文案已改好，待你发布）
- [x] 已开启 Private vulnerability reporting
- [x] 已改 `zhifan` 的 README / NOTICE / 模板并合并 PR #1
