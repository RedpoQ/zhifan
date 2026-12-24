# 三条学习路径最终验收（#1232）

> 状态：`ARCHIVED` —— 验收报告，不是规范。本文的每个 `PASS` / 数字只对它自己写明的候选
> SHA、平台与场景成立；引用时连 SHA 一起引。
>
> 候选：`d35f5853de06a596805cb9f32fdf6efa0efa81a1`（tree `4403110da47dc0333ec4e93811dd1858dff39124`，
> 分支 `perf/final-acceptance-1232`，业务代码零改动）
> 基线：`0686f6428bedc368da094b93124066ef7186df91`（#1225 基线合并提交）
> 平台：Omarchy Linux（Arch + Hyprland/Wayland，i5-13490F，16 核，32 GB），2026-12-24
> Provider：未配置、未调用，`provider_calls = 0`

## 1. 结论

| 验收项 | 结论 | 依据 |
| --- | --- | --- |
| 三条路径可测量、可重复（#1225 基线复跑） | `PASS` | §3，每条路径 5 次运行，0 错误，`real_provider` 显式 `NOT RUN` |
| 「开始学习」首屏可见工作区 p50 ≤ 300 ms | `PASS`（click 流 p50 83 ms） | §4.1 |
| 「开始学习」首次进入请求数下降 ≥ 70% | **`FAIL`**（当前树 0.0%；#1226 候选 head 54.5%） | §4.2 |
| 讲解首个有效内容与完整完成时间分别记录 | `PASS`（preview p50 100.6 ms / finish p50 301.4 ms，隔离假模型） | §3.2 |
| 巩固测试首题与完整完成时间分别记录 | `PASS`（firstItem p50 147.1 ms / finish p50 293.6 ms，隔离假模型） | §3.3 |
| 现有功能旅程（含重复点击、刷新、重启恢复） | `PASS` | §5.1 |
| 取消、重试、旧版本保留、并发、重启中断 | `PASS`（定向测试） | §5.2 |
| 无模型环境可打开工作台并给出明确不可用提示 | `PASS` | §5.1、§5.3 |
| 架构门禁 | `PASS`（26 个门禁文件，324 条断言） | §6 |
| 真实 Provider 性能 | `NOT RUN` | §7 |
| Linux 桌面（WebKitGTK 真实窗口） | `NOT RUN` | §7 |
| Windows 桌面（WebView2 / 打包产物） | `NOT RUN` | §7 |

一句话：三条路径的**机制**与**稳定性**已验收通过，讲解/巩固的首个有效内容分别在完整生成结束前
100 ms 级、147 ms 级可见（隔离假模型）；但 **#1232 的「请求数下降 ≥ 70%」在当前树与当前
#1226 候选 head 上都不达标**，且 #1226 候选在验收期间仍在被改写，证据无法绑定到稳定 head。

## 2. 候选与证据身份

```text
git rev-parse HEAD          d35f5853de06a596805cb9f32fdf6efa0efa81a1
git rev-parse HEAD^{tree}   4403110da47dc0333ec4e93811dd1858dff39124
git status --short          验收开始时为空；仅新增验收脚本与本报告
```

证据目录（`git-ignored` 运行产物，路径在本机 worktree 内）：

| 证据 | 路径 |
| --- | --- |
| 三条路径测量 | `.logs/perf/acceptance-1232/final/{start-learning,generate-explainer,consolidation-test}-result.json` |
| 首屏请求数（当前树） | `.logs/perf/acceptance-1232/page-1226/.../evidence/result.json`（候选 = 本次工作树，基线路基见 §4.2 注） |
| 首屏请求数（#1226 候选） | `.logs/perf/acceptance-1232/page-1226-clean/.../evidence/result.json` |
| 真实无模型浏览器旅程 | `.logs/verify-backend-flow/20261224-102914-168739/` |
| 后端定向测试 + 门禁 | `.logs/verify/backend-20261224-103122-6Bu0In.log` |
| 前端定向测试 | `.logs/verify/frontend-20261224-103303-n1syjH.log` |
| 门禁单独复跑 | `.logs/acceptance-1232-gates.log` |

## 3. 三条路径最终性能测量（#1225 基线复跑）

命令（每条路径独立数据根，与 [scripts/perf/README.md](../../scripts/perf/README.md#learning-paths-1225)
的写法一致；`--runs 5`）：

```bash
for PATH_NAME in start-learning generate-explainer consolidation-test; do
  bash scripts/backend-python.sh "$PWD/scripts/perf/learning-paths/bench.py" \
    --path "$PATH_NAME" --runs 5 \
    --workdir "$PWD/.logs/perf/acceptance-1232/final/$PATH_NAME" \
    --output "$PWD/.logs/perf/acceptance-1232/final/$PATH_NAME-result.json"
done
```

环境：`gitHead=d35f5853`、`worktreeDirty=false`、`load1≈1.38`（16 核），SQLite 3.53.1，
隔离数据根 `ZHIFAN_IPC_DATA_DIR`，同步 `httpx.HTTPTransport` 网络守卫开启，无 Provider。

三类证据严格分开，**不得互相替代**：

- `EXPECTED_UNAVAILABLE`（无模型）：只证明无模型时的明确失败与零写入，不是性能。
- `CACHE_HIT_MEASURED`：只证明缓存读取/回放成本，不是生成速度。
- `ISOLATED_MEASURED`（隔离假模型）：只证明本机后端请求编排、序列化、重试、持久化与
  预览可见顺序；**不含真实 Provider 网络与生成耗时**。
- `real_provider`：`NOT RUN`。

### 3.1 开始学习

| 场景 | 状态 | runs | p50 ms | p95 ms | 模型调用 | 写入 |
| --- | --- | --- | --- | --- | --- | --- |
| `fresh_thread_create` | `MEASURED` | 5 | 22.82 | 25.27 | 0 | 1 |
| `existing_thread_reuse` | `MEASURED` | 5 | 22.24 | 23.57 | 0 | 0 |

这两条是后端 HTTP 路径的时间，不含页面渲染与静态资源；页面级数字见 §4。

### 3.2 生成本节讲解

| 场景 | 状态 | p50 ms | p95 ms | 模型调用 | 重试 |
| --- | --- | --- | --- | --- | --- |
| `no_model_miss` | `EXPECTED_UNAVAILABLE` | 11.37 | 12.69 | 0 | 0 |
| `cache_hit` | `CACHE_HIT_MEASURED` | 34.51 | 37.62 | 0 | 0 |
| `isolated_fake_model_generate` | `ISOLATED_MEASURED` | 56.79 | 61.77 | 5 | 0 |
| `isolated_fake_model_retry` | `ISOLATED_MEASURED` | 45.61 | 73.18 | 10 | 5 |
| `isolated_fake_model_first_preview` | `ISOLATED_MEASURED` | 301.43 | 308.35 | 5 | 0 |
| `real_provider` | `NOT RUN` | — | — | — | — |

首个有效内容与完整完成（同一请求、同一预算）：

| 里程碑 | p50 ms | p95 ms | 5 次取值 |
| --- | --- | --- | --- |
| `previewMs`（首个可展示块） | 100.57 | 110.32 | 100.6 / 100.0 / 110.3 / 97.2 / 101.7 |
| `finishMs`（完整校验后落盘） | 301.40 | 308.33 | 308.3 / 300.5 / 299.5 / 308.3 / 301.4 |

无模型与缓存场景的 `writeStatements` 全为 0；只有生成场景写 1 次（发布 artifact）。

### 3.3 巩固测试

| 场景 | 状态 | p50 ms | p95 ms | 模型调用 | 重试 |
| --- | --- | --- | --- | --- | --- |
| `no_model_miss` | `EXPECTED_UNAVAILABLE` | 28.19 | 29.03 | 0 | 0 |
| `cache_hit` | `CACHE_HIT_MEASURED` | 23.38 | 24.03 | 0 | 0 |
| `isolated_fake_model_generate_and_submit` | `ISOLATED_MEASURED` | 46.94 | 51.10 | 5 | 0 |
| `isolated_fake_model_retry` | `ISOLATED_MEASURED` | 49.47 | 49.71 | 10 | 5 |
| `isolated_fake_model_first_question` | `ISOLATED_MEASURED` | 293.66 | 293.99 | 5 | 0 |
| `real_provider` | `NOT RUN` | — | — | — | — |

| 里程碑 | p50 ms | p95 ms |
| --- | --- | --- |
| `firstItemMs`（首题可读） | 147.06 | 152.55 |
| `finishMs`（整套题包落盘） | 293.63 | 293.99 |

### 3.4 测量工具的现实限制（本轮实测）

`--path all --runs 5` 在同一个进程、同一个数据根里跑三条路径会耗尽夹具：

```text
RuntimeError: fixture exhausted: 34/34 units consumed
```

34 = `max(12, 6*5+4)`，而三条路径合计消费超过它。该模式下 `consolidation-test` 的两个场景被判
`FAILED`（`isolated_fake_model_retry` 第 5 次、`isolated_fake_model_first_question` 全部 5 次），
写入 `.logs/perf/acceptance-1232/paths/result.json`。这是**测量入口的容量缺陷**，不是业务缺陷：
按 `scripts/perf/README.md` 的「one command per path」分别跑，同样的 5 次运行 0 错误（§3.1–§3.3）。
建议把 `sections_needed` 改成按所选路径与场景数计算，或在 README 把 `--path all` 的 runs 上限写明。

## 4. 首屏：可见时间与请求数

测量入口：`scripts/perf/acceptance-1232/bench.sh`（#1226 测量脚本的验收副本，测量方式不变，
只增加候选 head/tree 绑定与第二个更宽的分母），真实 Chromium、真实 uvicorn、隔离数据根、
无 Provider、`--pairs 5`，两侧交替运行。

```bash
bash scripts/perf/acceptance-1232/bench.sh \
  --workdir "$PWD/.logs/perf/acceptance-1232/page-1226-clean" \
  --root /home/redpoq/code/wt-1226-bootstrap \
  --candidate-dist "$PWD/.logs/perf/acceptance-1232/tree-69db329e/frontend/dist" \
  --base-dist  <上一步的 0686f642 基线构建> --pairs 5
```

### 4.1 「开始学习」首屏可见工作区

两个流，分开报，不混算：

| 流 | 定义 | 候选 p50 | 基线 p50 | 判定 |
| --- | --- | --- | --- | --- |
| `click` | 在学习地图按下「开始学习」→ `h1[data-thread-revision]` 与 `workbench-view-body` 出现 | **83 ms** | 79 ms | **PASS ≤ 300 ms** |
| `direct` | 直接加载 `/threads/<id>`（书签式深链）→ 同一可见点 | 421 ms | 425 ms | 不计入该判据 |

`click` 5 次取值：68 / 84 / 83 / 84 / 82 ms（基线 75 / 83 / 84 / 79 / 69 ms）。
`direct` 慢在静态资源与外壳绘制（`shell` 标记 ≈ 107–111 ms 之后才谈首屏数据），与 #1226 的读取
合并无关；把 `direct` 当成「开始学习」判据会得到相反结论，因此这里只报不判。

### 4.2 首次进入请求数（70% 目标）

分母定义（不缩小口径）：`requests` = 页面在打开一个线程时发出的**每一个** `/api/` 请求
（`Network.requestWillBeSent` 计数）；`allRequests` = 同一窗口内 CDP 看到的**全部**网络请求
（静态资源、字体、图片都算）。两个分母都报。

| 树 | `/api/` 请求 | 全部请求 | 字节 | `bootstrap` 路由 |
| --- | --- | --- | --- | --- |
| 基线 `0686f642` | 11 | 29 | 24 556 | 无 |
| 当前候选 `d35f5853`（本验收树） | 11 | 29 | 24 556 | 无 |
| #1226 候选 `69db329e` | 5 | 25 | 31 238 | 有 |

- **当前树（`d35f5853`）相对基线：`/api/` 请求 11 → 11，下降 0.0%。**
- **#1226 候选 head `69db329e` 相对基线：11 → 5，下降 54.5%**；`allRequests` 29 → 25，下降 13.8%；
  字节 24 556 → 31 238（**增加 27.2%**）。click 流 17 → 13（23.5%）。

因此：

1. 以 `/api/` 请求为分母，**#1226 的 70% 目标未达标**（54.5% < 70%）。
2. 以全部网络请求为分母，下降仅 13.8%，更不能写成达标。
3. 更早的一次运行（`.logs/perf/.../stb-1229-final`、`run6`）曾报 11 → 3 = 72.7%，但：
   - `run6` 的 `run.txt` **没有记录候选 head**，无法绑定到某个提交；
   - 该结果早于把入口拆成 `bootstrap` + `entry-extras` 两次读取、并把讲解缓存读回面板的提交；
   - 当前 head 的路径清单里正是多出这两条：`GET /api/study-threads/<id>/entry-extras?thread_limit=20`
     与 `GET /api/artifacts/explainers?...checkModel=true`。
   所以 72.7% 属于**已被后续提交取代的旧候选**，不能作为达标证据。
4. #1226 候选在验收期间**仍在被改写**：head 从 `45a80873` 变为 `69db329e`，工作树有 12 个未提交
   文件（含 `frontend/src/pages/StudyThreadPage.tsx`、`thread-read-seed.ts`、`use-model-readiness.ts`）。
   本轮把候选前端**从 `69db329e` 的 git archive 重新构建**后测量，排除了脏工作树影响；即便如此，
   该 head 在测量后仍可能被改写，70% 的判定必须在候选冻结后重做。

## 5. 功能与稳定性

### 5.1 真实无模型浏览器旅程

```bash
bash scripts/with-accept-port.sh env VERIFY_BROWSER=1 bash scripts/verify-backend-flow.sh
```

`result=PASS`，`browser=PASS`，`restart_recovery=PASS`，驱动 Playwright（每次新 context），
隔离数据根 `.logs/verify-backend-flow/20261224-102914-168739/repo/data`，后端重启
`backend_pid_before=168789 → backend_pid_after=170573`。

覆盖到的用户动作与事实：上传资料 → 「资料已可阅读，尚未组织教学」→ 组织教学 → 阅读不建线程
→ 显式「开始学习」→ **再次点同一单元仍是同一线程**（`06-same-thread-no-duplicate`）→ 作品笔记
自动保存 → 刷新恢复 → 打开教练得到「教练暂不可用」→ 从列表重开 → 第二章 → 回忆与自评 →
重启后两章草稿与 `noteRevision=2` 恢复。副作用计数：

```json
{"documents":1,"pages":1,"chunks":2,"learning_units":2,"study_threads":2,
 "notes":2,"note_revisions":4,"answer_attempts":2,"attempt_self_assessments":1,
 "review_tasks":1,"provider_calls":0}
```

`agent-capability.json`：`runtime_ready=false`、`reason=no_runtime`、`activeProviderId=null` ——
无模型边界是真实的，不是 mock。本章节不含讲解/题包模型生成：那三个能力在无 Provider 时按契约
明确失败（§5.3）。

### 5.2 取消 / 重试 / 旧版本保留 / 重启中断 / 并发（定向测试）

```bash
bash scripts/verify.sh backend \
  --test tests/test_explainer_generation_sessions.py \
  --test tests/test_explainer_preview.py \
  --test tests/test_practice_pack_generation_sessions.py \
  --test tests/test_practice_pack_first_item_preview.py \
  --test tests/test_study_thread_explainer_practice.py \
  --test tests/test_agent_keyless_capability.py
```

`465 passed`（含 26 个架构门禁文件，`backend_architecture_gates=once`），exit 0。
逐条判据由这些测试名承载（摘录）：

| 判据 | 讲解（#1228/#1230） | 巩固测试（#1229/#1231） |
| --- | --- | --- |
| 重复点击 / 幂等 | `test_an_identical_start_joins_the_running_session`、`test_a_replayed_idempotency_key_reuses_the_result_instead_of_paying_again` | `test_two_identical_requests_cost_one_model_call`、`test_replaying_a_completed_key_costs_no_model_call` |
| 刷新 | `test_reading_the_binding_is_idle_then_reports_the_latest_session` | `test_a_reload_reads_the_running_session_without_starting_one`、`test_a_reloaded_pane_never_restores_a_preview` |
| 取消 | `test_cancel_keeps_the_old_artifact_and_settles_the_session`、`test_a_cancel_between_the_claim_and_the_thread_reaches_the_model_zero_times` | `test_cancel_writes_nothing_and_settles_the_session`、`test_a_cancel_and_a_publish_are_exclusive_in_one_transaction` |
| 失败/取消保留旧版本 | `test_a_failed_session_keeps_the_previous_artifact_readable`、`test_a_degraded_candidate_never_replaces_a_usable_explanation` | `test_a_model_failure_keeps_the_previous_pack_readable`、`test_a_cancel_that_lands_after_the_publish_changes_nothing` |
| 重试 | `test_replaying_a_failed_key_returns_the_failure_and_a_new_key_runs_again`、`test_a_retry_inside_one_session_never_shows_the_first_reply` | `test_a_new_key_after_an_explicit_failure_runs_again`、`test_a_rule_violation_still_uses_the_pipeline_retry` |
| 后端重启 | `test_a_restart_interrupts_an_unfinished_session_and_the_next_request_runs`、`test_real_startup_hook_reconciles_the_unfinished_session`、`test_a_restart_drops_the_preview_of_an_unfinished_attempt` | `test_a_restart_interrupts_an_unfinished_session_without_charging_again`、`test_the_next_request_after_an_interrupt_runs_once` |
| 并发上限 | `test_the_in_flight_bound_refuses_instead_of_queueing_without_limit` | `test_a_running_row_holds_its_slot_only_while_it_runs` |
| 预览安全 | `test_a_preview_is_plain_text_without_internal_fields`、`test_a_reply_that_fails_final_validation_never_publishes_the_preview` | `test_the_answer_key_rationale_takeaway_and_hint_never_appear`、`test_reading_a_preview_creates_no_attempt_weakness_or_card`、`test_a_failed_pack_validation_withdraws_the_preview` |

前端：

```bash
bash scripts/verify.sh frontend \
  --test src/components/study-thread/ThreadExplainPane.test.tsx \
  --test src/components/study-thread/ThreadExplainPane.anchor-idempotency.test.tsx \
  --test src/components/study-thread/ThreadPracticePackPane.session.test.tsx \
  --test src/components/study-thread/ThreadPracticePackPane.test.tsx \
  --test src/lib/clients/study-threads.test.ts \
  --test src/lib/clients/practice-pack-sessions.test.ts
```

`Test Files 6 passed / Tests 202 passed`，lint 与 build 通过。

### 5.3 无模型语义

- 讲解 `GET /api/artifacts/explainers?...&checkModel=true`：503 `MODEL_NOT_CONFIGURED`，
  见 §3.2 `no_model_miss`（`EXPECTED_UNAVAILABLE`，0 模型调用、0 写入）。
- 巩固测试：`test_a_no_model_backend_answers_the_owner_reason`（`EXPECTED_UNAVAILABLE`）。
- 教练：旅程里真实得到「教练暂不可用」（§5.1）。

## 6. 架构门禁

```bash
bash scripts/verify.sh backend --test ...            # 见 §5.2，含门禁 once
bash scripts/backend-python.sh -m pytest $(bash scripts/verify.sh --list-arch-gates) -q
```

- 门禁文件 26 个（`tests/test_architecture_gate_*.py` + `tests/test_model_budget_gate.py`），
  单独复跑 324 条断言全部通过，exit 0（`.logs/acceptance-1232-gates.log`）。
- Ruff 债务棘轮：`RUFF BASELINE: PASS — 1633 diagnostics; no per-file rule count increased`。
- 本次改动只新增 `scripts/perf/acceptance-1232/` 与本报告，未触碰 `backend/app`、`frontend/src`、
  `desktop/` 与任何门禁基线。

## 7. 明确未执行（不得写成 PASS）

| 项目 | 状态 | 原因 |
| --- | --- | --- |
| 真实 Provider 的讲解/题包生成性能与质量 | `NOT RUN` | 任务禁止付费 Provider；无 Provider 配置；同步 httpx 守卫开启 |
| Linux 桌面真实窗口（WebKitGTK + `mygo-automation`） | `NOT RUN` | 本轮不做桌面动作；它只证开发态页面与视觉回读 |
| Windows 桌面（WebView2、IPC、打包产物） | `NOT RUN` | 需在 Windows 11 VM 跑固定 journey；本机 Linux 不冒充 |
| 冷启动 | `NOT RUN` | 本轮全部为暖启动 |
| PDF/DOCX/PPTX 导入 | `NOT RUN` | 只验证 Markdown |
| OpenCode Browse 探索式验证 | `BLOCKED` | 本机 CLI/扩展/MCP 未安装（见 `scripts/check_browse.py`） |

## 8. 阻塞与建议

1. **70% 请求目标未达标**（`/api/` 11 → 5 = 54.5%，全部请求 29 → 25 = 13.8%）。要么把
   `entry-extras` 与讲解缓存重新并入首屏单次读取，要么在 #1226 上显式修订目标并写清分母。
   当前状态不能按「下降 70%」宣布完成。
2. **#1226 候选未冻结**：验收期间 head 变化且工作树有 12 个未提交文件。合并前必须冻结候选、
   重跑本报告的 §4.2，并让证据绑定该 head。
3. **字节回退 27.2%**（24.6 KB → 31.2 KB）。请求数下降用载荷变大换来，弱网/桌面 IPC 上可能反噬；
   建议在 #1226 的报告里同时给出字节与真实 Provider 下的生成时延，不只报请求数。
4. **`--path all` 夹具耗尽**（§3.4）：建议按所选路径计算 `sections_needed`，或在 README 写明
   `--path all` 的可用 runs 上限，避免下一轮验收再次得到 `FAILED` 场景。
5. `direct` 深链首屏 p50 ≈ 421 ms 与 #1226 无关（静态资源与外壳），若产品要按深链判 300 ms，
   需要单列静态资源预算，不能拿 click 流的数字代替。
