# 知返 Harness Benchmark V1 — 六场景基线（2026-12-09）

**这份报告只做测量，不做优化。** 它给出一个可重复的入口、一次干净运行的原始数字，以及由这些数字
支撑的优化候选。本轮没有改动任何 prompt、skill、工具、模型参数或产品架构。

- 核对基线：`origin/main@dada39d7`（PR #672 合入后），工作分支 `feat/harness-benchmark-v1`
- Harness：产品自带的 DSH 运行时（`@deepseek-ai/dsh`），未替换、未包装
- 模型：`opencode-go/deepseek-v4.1-flash`，同一供应商、同一模型、贯穿六个场景
- 网关：本机 Magpie `0.1.5560`（`http://192.168.208.1:3425`，WSL 经路径准入）
- 数据根：每次运行独立（`<out>/data`），与产品日常数据完全分开
- 时间：2026-12-09 22:17–22:27（本地时间），运行目录 `20261209-221758`

## 1. 可重复的入口

```bash
bash scripts/backend-python.sh -u "$PWD/scripts/harness-benchmark.py" \
    --gateway http://192.168.208.1:3425 \
    --gateway-admission-key "$(cat <magpie wsl key>)" \
    --model opencode-go/deepseek-v4.1-flash \
    [--only free --only practice] [--keep]
```

一次运行做四件事，全部复用现有实现：

1. 用 `scripts/verify-real-flow.py` 的启动器与 HTTP 客户端起一个隔离后端（独立 `HOME`、独立数据根、
   独立端口、真实 DSH、真实供应商）；
2. 只用产品已有的公共 API 驱动六个场景（`/api/study-threads`、`/api/agent/runs`、
   `/api/artifacts/explainers`、`/api/study-threads/{id}/practice-pack`、`/api/agent/actions/{id}/confirm`）——
   不加端点、不加表、不加调度器、不加依赖；
3. 读**网关自己记录的**请求行（`/v1/magpie/usage/requests`）和**产品自己持久化的**数据（只读 SQLite），
   按步骤时间窗归到「教练 / 直连 / 探针」三条路径；
4. 写 `scenarios.json`（全部原始事实）、`summary.md`（当次表格）、`context-windows.json`（要读的
   Context 卡身份）、`backend.log`、`home/`、`data/`。

退出码 = 未干净完成的场景数。

### 身份方案：一个场景一个 App 键

网关的 Context 评分按 **agent** 算。六个场景共用一个键就无法在 Context 页拆开，所以每个场景自报一个身份：

| 场景 | 身份键 | Context 卡上的名字 |
| --- | --- | --- |
| 自由学习 | `magpie-zhifan-bench-free` | `zhifan-bench-free` |
| 教材陪学 | `magpie-zhifan-bench-material` | `zhifan-bench-material` |
| 教学 Skill | `magpie-zhifan-bench-skill` | `zhifan-bench-skill` |
| 工件与工具调用 | `magpie-zhifan-bench-artifact` | `zhifan-bench-artifact` |
| 练习与点评 | `magpie-zhifan-bench-practice` | `zhifan-bench-practice` |
| 长会话与重启 | `magpie-zhifan-bench-long` | `zhifan-bench-long` |

产品自身流量仍是 `magpie-zhifan` → `zhifan`，本基准不改它、不借用它。键名是身份，不是凭据：
loopback 网关接受任意 token；跨主机时用 `/wsl-<key>/v1` 路径准入，`Authorization` 仍带 App 键。

### 三条路径分开算

| 路径 | 谁发的 | 在 Context 页的位置 |
| --- | --- | --- |
| 教练（coach） | DSH 运行时里的教练 run | 该身份卡的评分主体 |
| 直连（direct） | 讲解工件、题包生成（不经过 DSH） | 同一身份卡里混在一起，**所以本报告分开列** |
| 探针（probe） | `GET /v1/models` | 网关不为它记请求行，单独测延迟 |

「一个身份一个总分」只回答「这个身份整体健不健康」，不能拿来判断教练 Harness 的好坏。判断 Harness 看教练行。

## 2. 一次干净运行的数字

### 2.1 教练路径（Harness 本体）

| 场景 | 请求 | 会话 | 起步 | 典型 | 最大 | 每轮增长 | 缓存命中 | 中位 | p90 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| free | 6 | 1 | 998 | 1,147 | 4,481 | +700 | 72.6% | 10.3s | 23.3s | 6×200 |
| material | 4 | 1 | 2,482 | 1,890 | 4,758 | +1,767 | 58.2% | 11.1s | 20.8s | 4×200 |
| skill | 7 | 1 | 1,796 | 1,796 | 5,674 | +4,021 | 55.2% | 10.5s | 26.9s | 7×200 |
| artifact | 2 | 1 | 3,759 | 4,255 | 4,751 | +992 | 35.8% | 16.1s | 26.2s | 2×200 |
| practice | — | — | — | — | — | — | — | — | — | 该场景无教练调用 |
| long | 17 | 1 | 2,976 | 1,608 | 4,758 | +412 | 73.9% | 8.7s | 18.5s | 17×200 |

每个身份每条路径的停止原因也在 `scenarios.json` 里（`stop` / `tool_calls`）。教练请求没有一条非 200。

### 2.2 直连路径（不经过 DSH，单独看）

| 场景 | 调用 | 提示词 | 缓存命中 | 中位 | p90 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| artifact | 2（讲解工件） | 4,751 | **0%** | 42.2s | 58.1s | 一次性大提示词，无复用 |
| practice | 1（题包） | 671 | **0%** | 27.9s | 27.9s | 一次性小提示词，无复用 |

### 2.3 连接探针

六次探针全部 `200`，各 47–71 ms，`GET /v1/models` 可见 62 个模型。它不进请求明细，也不进上面的请求数。

### 2.4 网关 Context 评分（按身份，读取时间 22:30–22:33）

总分 100 = 缓存 35 + 起步轻 25 + 增速 20 + 可靠性 20。**这是当天该身份全部流量的汇总**，见 §5 限制。

| 身份 | 请求·会话 | 总分 | 评级 | 缓存 | 起步轻 | 增速 | 可靠性 | 典型 | 最大 | 起步 | 每次增长 | 缓存命中 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `zhifan-bench-free` | 15·5 | 88 | 优秀 | 23/35 | 25/25 | 20/20 | 20/20 | 5.3K | 7.5K | 3.5K | +1.4K | 58.55% |
| `zhifan-bench-material` | 10·3 | 87 | 优秀 | 22/35 | 25/25 | 20/20 | 20/20 | 5.1K | 7.5K | 3.6K | +1.7K | 56.08% |
| `zhifan-bench-skill` | 26·3 | 89 | 优秀 | 24/35 | 25/25 | 20/20 | 20/20 | 6.3K | 10K | 3.4K | +944 | 62.28% |
| `zhifan-bench-artifact` | 9·6 | 79 | 良好 | 14/35 | 25/25 | 20/20 | 20/20 | 4.8K | 8.9K | 3.5K | +2.4K | 36.42% |
| `zhifan-bench-practice` | 3·3 | 65 | 一般 | **0/35** | 25/25 | 20/20 | 20/20 | 671 | 671 | 69 | — | — |
| `zhifan-bench-long` | 33·2 | 89 | 优秀 | 27/35 | 25/25 | 20/20 | **17/20** | 6.5K | 8.5K | 3.5K | +955 | 69.64% |
| `zhifan`（产品） | 23·11 | 88 | 优秀 | 23/35 | 25/25 | 20/20 | 20/20 | 5.3K | 9K | 3.5K | +2.1K | 60.28% |

提示词构成（同一批身份）：

| 身份 | 系统 | 工具 | 技能 | 记忆 | 文件 | 工具结果 | 会话内容 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| free | 44% | 15% | 3% | 3% | — | 6% | 30% |
| material | 44% | 17% | 3% | 3% | — | 4% | 30% |
| skill | 33% | 13% | 1% | 2% | — | 8% | 43% |
| artifact | 33% | 13% | 2% | 2% | — | 9% | 41% |
| practice | 10% | — | — | — | — | — | 90% |
| long | 35% | 14% | 2% | 2% | — | 7% | 41% |
| `zhifan` | 32% | 13% | 2% | 2% | — | 8% | 42% |

六张卡里只有 `practice` 和 `artifact` 掉分，掉的全是缓存项：一个是 0/35，一个 14/35。

### 2.5 工具调用

| 场景 | 调用 | 成功 | 成功率 | 按工具 | 失败原因 |
| --- | --- | --- | --- | --- | --- |
| free | 4 | 3 | 75% | `artifact_create`×2、`skill`×2 | `Error: a practice question needs the run's authorized learning material` |
| material | 3 | 3 | 100% | `artifact_create`×1、`skill`×2 | — |
| skill | 4 | 4 | 100% | `artifact_create`×1、`study_thread_suggest_practice`×1、`skill`×2 | — |
| artifact | 2 | 2 | 100% | `artifact_create`×1、`note_create`×1 | — |
| practice | 0 | — | — | — | 该场景无工具调用 |
| long | 10 | 10 | 100% | `artifact_create`×3、`study_thread_suggest_practice`×2、`skill`×5 | — |
| **合计** | **23** | **22** | **95.7%** | | |

`artifact` 场景里教练提出的 `note.create` 走人工确认，确认后才执行；未确认时该 run 会在确认窗口后以
`interrupted` 结束——这是产品行为，不是失败，本场景按用户会做的方式确认。

### 2.6 教学任务完成率与持久化证据

| 场景 | 教练 run | 完成 | 教学产出 | 持久化（独立数据根） |
| --- | --- | --- | --- | --- |
| free | 2 | 2 | 两轮引导式追问 + 一张工件 | `agent_runs` 2 completed、`artifacts` 1 |
| material | 2 | 2 | 两轮材料陪学 | `agent_runs` 4、`artifacts` 2（累计） |
| skill | 3 | 3 | 三种模式各一轮，加载 `learning-diagnosis` / `retrieval-practice` | `agent_runs` 7、`artifacts` 3 |
| artifact | 1 | 1 | 讲解工件 `status=generated`、`provenance=model`、7 条报文节点；笔记落库 | `agent_runs` 8、`artifacts` 5 |
| practice | 0 | — | 题包 3 题（`true_false` + 两道 `single_choice`）；答对不排复习，答错排复习并给 `dueAt` | `answer_attempts` 2 |
| long | 7 | 7 | 六轮追问 + 重启后继续一轮 | `agent_runs` 15（含前序场景累计） |

合计：**15 个教练 run 全部 `completed`，0 个 failed/cancelled/interrupted**。

跨重启恢复（`long`）：

- 重启前线程包：`checkpoints=0`、`revision=1`、`conversation=conversation-c7bb93f2dc9a42c2ba6fb3cb48b57eaa`；
- 后端停止 → 同一数据根、同一端口重启 → 线程包**逐字段相同**；
- 重启后再发起一轮教练 run：`state=completed`，`conversationId` 与重启前一致（同一会话延续）。

### 2.7 教学 Skill 激活

| 模式 | 加载的 Skill | 工具调用 |
| --- | --- | --- |
| `guided` | `learning-diagnosis` | 1 |
| `direct_answer` | **无** | 0 |
| `independent_practice` | `retrieval-practice` | 3 |

同一线程内三种模式切换，Skill 随之切换；`direct_answer` 这一轮没有加载任何 Skill（见 §4 候选 3）。

## 3. 现象（只记录，不改）

1. **直连生成完全不进缓存**：讲解工件（4.8K 提示词）与题包（671）都是一次性调用，缓存命中 0%，
   中位延迟 42.2s / 27.9s，明显高于教练路径的 8.7–16.1s。
2. **教材陪学的起点最重**：起步 2,482 是自由学习 998 的 2.5 倍，因为单位原文随 run 一起进上下文。
3. **Skill 场景单轮增长最大**：起步 1,796 → 最大 5,674（+4,021），三次切换里每次换模式都要重载 Skill。
4. **无资料线程里的练习题工具会报错**：`free` 的四次工具调用里，教练在一条没有资料的线程上尝试
   生成练习题，工具返回 `a practice question needs the run's authorized learning material`。
5. **长会话没有把历史反复重发**：17 次请求、缓存命中 73.9%、每轮增长 +412，说明历史裁剪生效。
6. **Context 卡按天聚合**：`free` 卡显示 15 个请求，而本轮干净运行只有 6 个——这张卡把当天更早两次
   中止尝试的流量也算进去了（见 §5）。

## 4. 优化候选（下一阶段，本轮不实施）

每条都写了现有证据和验证方式；没有证据支撑的想法不列。

| # | 候选 | 现有证据 | 若实施，怎么验证 |
| --- | --- | --- | --- |
| 1 | 直连生成的提示词前缀稳定化（讲解工件、题包） | 两条直连路径缓存命中 0%，`practice` 卡 0/35、`artifact` 卡 14/35；延迟 42.2s / 27.9s | 同一场景重跑，比对 `direct` 行的缓存命中率与中位延迟，以及 `zhifan-bench-practice` / `-artifact` 卡的缓存子分 |
| 2 | 无资料线程的工具面收敛，或让该错误可被教练纠正 | `free` 工具成功率 75%，唯一失败是 `artifact_create` 缺授权资料 | 重跑 `--only free`，比对工具成功率与 run 完成率 |
| 3 | `direct_answer` 模式的 Skill 路由 | 三种模式里只有 `direct_answer` 未加载 Skill | 重跑 `--only skill`，看第三列是否出现 Skill，并比对 `skill` 行提示词构成里的「技能」占比 |
| 4 | 教材陪学的起步体积 | 起步 2,482 vs 自由学习 998 | 重跑 `--only material`，比对起步与最大 token，以及 `zhifan-bench-material` 卡的「起步轻」「增速」子分 |
| 5 | 长会话的可靠性 17/20 | `zhifan-bench-long` 卡可靠性 17/20（本轮干净运行的 17 次请求全是 200） | 先复现：连续两天只跑 `--only long`，看该子分是否复现，再决定是否算问题 |

候选 5 特别说明：本轮干净运行没有任何非 200，所以 17/20 来自当天更早的流量（前两次尝试里有中断的
run）。在把它当成问题之前，应该先按 §5 的办法取一次窗口干净的读数。

## 5. 已知限制

1. **Context 卡按天**：网关的 Context 页只有「今天 / 7 天 / 30 天 / 全部」四个窗口，没有「某次运行」。
   所以卡片上的请求数、缓存命中是**该身份当天累计**，而本报告 §2.1–§2.2 的数字是**本次运行**按步骤
   时间窗切出来的。两者的请求数不同是正常的：`free` 卡 15 vs 本轮 6。要一张只含单次运行的卡，
   就在当天只跑一次；否则读卡片时必须连同读的时间一起引用。
2. **探针不进请求明细**：`GET /v1/models` 不写 usage 行，所以探针只有本驱动测到的延迟，没有网关侧的记录。
3. **单次测量**：每个场景只跑了一遍，没有方差、没有置信区间。要比较两个 Harness 版本，应当各跑多次取中位。
4. **会话数偏多**：`artifact` 卡显示 6 个会话而本轮只有 3 个 run——讲解工件这类无 `conversationId` 的
   直连调用由网关按提示词开场哈希自行归并（PR #672 已记录的限制），本轮不处理。
5. **单一模型、单一供应商、单机（WSL）**：换模型或换平台需要重跑，不能外推。

## 6. 采集证据

本次运行的原始证据在任务 worktree 的 `.logs/harness-benchmark/20261209-221758/`
（git-ignored，未入库）：`scenarios.json`、`summary.md`、`context-windows.json`、`backend.log`、`data/`、`home/`。

可复核的部分：`scenarios.json` 里每条事实都带时间戳，能对上 `backend.log` 的请求行，也能对上
`data/index/zhifan.sqlite3` 的行数。Context 读数来自 Magpie 窗口「用量 → 上下文」，读取时间为
2026-12-09 22:30–22:33。
