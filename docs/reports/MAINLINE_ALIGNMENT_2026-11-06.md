# 主线产品与文档整理：2026-11-06

## 范围与可观察结果

输入：用户要求治理 GitHub 主线，覆盖开发、文档和产品形态。
结果：main 中可找到当前 PRD/UX、实现事实和任务入口；旧执行指令有历史标识；保留源码、旧记录及未决问题。
不变量：不回退业务代码，不改协议/状态/迁移/依赖/版本号；不将规划或历史测试冒充当前验收；不自动批准市场建议。
失败处理：主线若变化，重新核对候选与检查适用性；有真实阻断先修复；不强推或删除未知工作。
边界：修改文档及 Agent 读取入口；涉及当前任务/历史治理规则适用性，按高风险进行一次限定独立审查。

## 核对身份

- main：`0e24bb01d10f9db7f4e0b8205212460a49b16b1c`。
- 新 PRD：`docs/learning-agent-prd-20261105@1299e09fc89112545121f10e84199a04de9936d5`。
- 新 PRD 分支与 main 有其他前端快照差异；本次仅采用其 PRD 内容并按明确 UX 决定校正，不整条合入。
- 开放 PR：盘点时仅 #101（Draft，11-02 vNext PRD/R1 草案）。本次主线整理替代其产品文档入口；架构草案保留为历史未批准候选，不因关闭 PR 被删除或视为已批准。
- 主线历史读取 5 页，共 454 个 commit；第 6 页为空。分支列表 90 项；66 个分支头可达（含 main），24 个不可达。
- 仓库 main 的 protected 字段为 false；本轮不修改保护设置、CI 工作流或必需检查。
- GitHub Releases 查询为空；其他分发渠道和本机未提交/未推送工作未核对。

“头不可达”只证明该 SHA 不在 main 的祖先集合；不证明功能未通过其他提交集成，也不构成删除或整条合并依据。

## 文档问题与处理

| 问题 | 处理 |
| --- | --- |
| main PRD 是旧 Materials-first，更新停在分支 | 选择性引入新 PRD；资料路径保留，先学习后逐步规划、双交互方式写入目标行为 |
| Charter、README 仍用旧 alpha 发布/AI 角色叙事 | 同步当前方向；区分无 Key 基础能力和 Agent 核心体验 |
| 路线图继续恢复旧 alpha / R1 集成分支 | 当前入口指向实际 main 和明确用户任务；旧队列保留证据，不自动开工 |
| R1 宪章强制多角色/每项审计，与已冻结按风险规则冲突 | 标记历史；现行 TEST_GATE/REVIEW_POLICY/GIT_WORKFLOW 的标准保持 |
| 架构合同仍写正式 Desktop 拉 uvicorn、IPC 待做 | 按 Transport/Rust/worker/冻结 IPC 文档校正当前锚点 |
| Transport fetch、取消及配置路径描述已漂移 | 校正源码位置与能力边界，不声称所有页面取消完整 |
| CLAUDE 强制读已弃用前端规格 | 改读当前 PRD、UX、Scope，旧规格仅历史参考 |
| 当前发行版与下载资产缺本轮证据 | 移除未经核验的当前可下载断言，保留旧版本资料 |
| 市场建议可能被当成新批准范围 | 明确候选状态，未决产品语义不自动解除 |

旧文件原文可从本报告 main 固定提交访问；历史语义与测试结果不重写。

## 验证方式

本轮使用固定 GitHub 文件内容制作独立文档快照，逐文件 Git blob hash 与主线树核对后，在任务分支/独立 worktree 编辑。
这是用于文档 diff 的源码摘录，不冒充完整可运行检出；发布时以远端 main 的完整 tree 为基底，仅替换列明的文档 blob，其余代码必须保持相同 SHA。

按 TEST_GATE 的文档/治理行执行：未暂存与已暂存 diff 空白检查、链接与活跃引用、事实与候选区分、私人信息检查；独立审查一次，只针对实际 diff。
未运行产品测试、构建、真实 Provider 或 Windows 验收，因为没有修改其行为。远端 CI 结果另看 PR，不能从本报告推定 PASS。
实际命令、结果与独立审查结论记录在本次 PR；无执行证据的项目不记通过。

## 分支盘点（保留，不删除）

以下是整理前快照。新任务使用实际 main；不可达分支须逐项核对内容、依赖、历史集成方式和对应验证。
旧 PRD 分支的产品内容已选择性吸收；其其余文件不能随文档一起回退主线。

| 分支 | 头 SHA | 相对盘点 main |
| --- | --- | --- |
| `RedpoQ/fix-s3a-f01-focus-return` | `e2a9f9c583c7281fc313fc2eb3a7a1f231f2d243` | 头可达；历史保留 |
| `RedpoQ/fix-s3a-f02-materials-overflow` | `08ebf3aeac36e04452fd97df1e33531c7091f658` | 头可达；历史保留 |
| `RedpoQ/fix-s3a-windows-followup` | `88885f0fee98e20a17f48855e7127e242d2f6650` | 头可达；历史保留 |
| `RedpoQ/fix-sprint2-analysis-truthfulness-gate` | `48a0c3fd89d7eff04a2daa0cae505f64dcd1b026` | 头可达；历史保留 |
| `RedpoQ/orca-pi-readonly-smoke` | `ebc55b6c394b1c8d517de8de2170b46b793a9e0b` | 头可达；历史保留 |
| `RedpoQ/s3a-agy-tests` | `f763f071e253f2ca5fa78d2704f914a55b1025e2` | 头不可达；保留并按内容评估 |
| `RedpoQ/s3a-codex-ui` | `334330e0d7eed5e75ba4a394dd08f8c9098615e3` | 头不可达；保留并按内容评估 |
| `RedpoQ/s3a-coordinator` | `25991d6fa71a03242db3b3697ed417c0e83f8e37` | 头可达；历史保留 |
| `RedpoQ/s3a-integration` | `911107bf00ccd475c03b0c5926dbc6b15f19e2bf` | 头可达；历史保留 |
| `RedpoQ/s3a-review` | `911107bf00ccd475c03b0c5926dbc6b15f19e2bf` | 头可达；历史保留 |
| `RedpoQ/sprint2-final-a-20261014` | `3014205f7a428dca4affe0e7a1740b5a005aeab2` | 头可达；历史保留 |
| `RedpoQ/sprint2-final-b-20261014` | `3014205f7a428dca4affe0e7a1740b5a005aeab2` | 头可达；历史保留 |
| `RedpoQ/sprint2-final-coordinator-20261014` | `3014205f7a428dca4affe0e7a1740b5a005aeab2` | 头可达；历史保留 |
| `RedpoQ/sprint2-p2-fix-20261014` | `3014205f7a428dca4affe0e7a1740b5a005aeab2` | 头可达；历史保留 |
| `RedpoQ/v02-s2-coordinator` | `11209cfc86932b8f6310c0b19ef1a31d0476522a` | 头可达；历史保留 |
| `RedpoQ/v02-s2-learning-task-ui` | `d49aa0fe8ac50ad46088ce3a014f90a20b1332ac` | 头可达；历史保留 |
| `RedpoQ/v02-s2-materials-ui` | `d49aa0fe8ac50ad46088ce3a014f90a20b1332ac` | 头可达；历史保留 |
| `RedpoQ/v02-s2-reading-recovery` | `b9dee91d35a7ab6c8b3d49618c97cf6195f25e99` | 头可达；历史保留 |
| `RedpoQ/v02-s2-reading-ui` | `d49aa0fe8ac50ad46088ce3a014f90a20b1332ac` | 头可达；历史保留 |
| `audit/d0-closeout-fresh-2026-08-19` | `a3ec9ae5984c793259f3522e2439f3b21d25827a` | 头不可达；保留并按内容评估 |
| `automation/pr21-keypoint-chip-patch` | `2ad730010ab666a6cecb166cf1a906937c935b6f` | 头不可达；保留并按内容评估 |
| `automation/pr21-sentinel-fix-sync` | `69a4e48d3dabdcc3f6358b34adb5d62519bc828c` | 头不可达；保留并按内容评估 |
| `chore/agent-roles` | `a6682b1472f483b5dd9e8ad9d30ed2ad06980b73` | 头不可达；保留并按内容评估 |
| `chore/agent-rules-20261015` | `c491f62601ee73740b3f033de0dcb5fd84b23043` | 头可达；历史保留 |
| `chore/codex-agent-config` | `faec1055e3899c92947ef245c0979a8594f65b43` | 头可达；历史保留 |
| `chore/collapse-to-single-agent` | `7e928d962beeb8bdbd5a48a248f40a16fe26403a` | 头可达；历史保留 |
| `chore/desktop-tooling-and-fixes` | `88e8f6273bf0bdd2f502a1b6ef3fc8694e264dd2` | 头可达；历史保留 |
| `chore/desktop-v1-integration` | `459091097dfd15973cc11ed787ddb04bb821a5a4` | 头不可达；保留并按内容评估 |
| `chore/drop-desktop-skill` | `ab20756d1001fc3f1c0ce41c1df95c7ecd6fb04f` | 头可达；历史保留 |
| `chore/r1-env-prep-20261102` | `1e83033313314ca5bf6668f9698a81c32f34eccb` | 头可达；历史保留 |
| `chore/r1-integration-v1` | `99d2120e7f3d0d432bd31823030e4f292f777438` | 头可达；历史保留 |
| `chore/review-scope-note` | `bf0673cbaa839f38b8e5c911ddd9e08b1cc277c8` | 头可达；历史保留 |
| `chore/reviewer-on-opus` | `fa974d42136f815e048e1d6d22d6812191ce8a85` | 头可达；历史保留 |
| `chore/v0.2-alpha-version` | `3c04ae2a579d5e369a514f2c43ac8696e59e5a37` | 头可达；历史保留 |
| `claude/issue-77-slow-state-636585` | `b567de88c256025fb11e1cbb50a773e5cc662067` | 头可达；历史保留 |
| `docs/fix-learning-model-doc-routing` | `19b087bbf4cd07a07965d662ab501f13da8affe7` | 头可达；历史保留 |
| `docs/issue-71-reprocess-history-20261101` | `c8056f99685e41baa3a8e0fd4346768cba2a8871` | 头可达；历史保留 |
| `docs/learning-agent-prd-20261105` | `1299e09fc89112545121f10e84199a04de9936d5` | 头不可达；保留并按内容评估 |
| `docs/learning-model-v1-freeze` | `82819e3ac02f7f839c8b96a5d7634c42d9b27757` | 头可达；历史保留 |
| `docs/phase-1-product-contract` | `c16e24b9453a88fde9bdc7cd3694962b2990ad20` | 头可达；历史保留 |
| `docs/v02-parallel-review` | `8e1658d9987ec6741b16dd8a3b7521bf8831d73b` | 头可达；历史保留 |
| `docs/v02-product-plan-20261022` | `112e68b664fc2408bc5d8da1cdfe7e182b9482df` | 头可达；历史保留 |
| `docs/vnext-prd-r1-design-20261102` | `e70ca42fa0401c5932468943b183ed16eea50fd7` | 头不可达；保留并按内容评估 |
| `feat/acceptance-release-check` | `9e1a0666b37d63bc174d895ca3e4aae190f61cff` | 头不可达；保留并按内容评估 |
| `feat/dev-one-click-launcher` | `1a4856dcb67b3de9af5310638daac84b601308dd` | 头不可达；保留并按内容评估 |
| `feat/integrated-local-runtime` | `82625493e55c1d4f086f767a680e38aa7b3b4400` | 头不可达；保留并按内容评估 |
| `feat/long-document-stability` | `745d335ce5213d4f7ce29123c06e974a4763fee5` | 头不可达；保留并按内容评估 |
| `feat/phase3a-source-fidelity` | `c16b1e0e3749c6c1a59d676addc67c99c860b1d4` | 头可达；历史保留 |
| `feat/phase3b-reading` | `e9a01f6a6dfae20809de36286e8b49cd002f696a` | 头可达；历史保留 |
| `feat/phase3c-no-key-loop` | `70854c84d6da86fe669c0c441fcc850624d26614` | 头可达；历史保留 |
| `feat/phase3d-ai-tasks` | `94b10bc671daa0e20c028a0203f2cfc6e8bef8f6` | 头可达；历史保留 |
| `feat/slice-0a-evidence-history` | `850f356bf9f129c82862a949a8600cc191d42b8a` | 头可达；历史保留 |
| `feat/slice-0b-observation-semantics` | `664d16c01aa55a19522d02aff832399a76e9a309` | 头可达；历史保留 |
| `feat/slice-1a-goal-objective-model` | `3ce3b1c6f445e1a160c724d595396b36c4810409` | 头可达；历史保留 |
| `feat/slice-1b-instrument-objective-binding` | `b0d7f7a681fdd1fe64b6318fa9181ec3b5b99ee8` | 头可达；历史保留 |
| `feat/slice-2a-evidence-interpretation` | `2a7d7fa5a50934f28a1ec4ca750e0023d5b56a43` | 头可达；历史保留 |
| `feat/slice-2b-evidence-aggregation` | `4114b5d344eb8751e69db4e29e20c658ffd14529` | 头可达；历史保留 |
| `feat/slice-3a-decision-action-trace` | `869038140a384d340da6e83c71b3a13edef273e9` | 头可达；历史保留 |
| `feat/slice-3b-deterministic-policy` | `8c857a66b15a26cd039894ca238ff7d516f2f938` | 头可达；历史保留 |
| `feat/slice-4a-learning-loop-projection` | `632d3bbb2d5ce4229f9712e19fbd891802328cf0` | 头可达；历史保留 |
| `feat/slice-4b1-action-session-execution` | `426313cf927765049bb67f9edddecfb48d5fd900` | 头可达；历史保留 |
| `feat/v02-learning-task-ui` | `649101fc9091647718141318052ca5e84b173b82` | 头可达；历史保留 |
| `feat/v02-materials-ui` | `a3e57f8dadffa20edc98acfab82442a7741251a1` | 头可达；历史保留 |
| `feat/v02-pi-frontend` | `ebc55b6c394b1c8d517de8de2170b46b793a9e0b` | 头可达；历史保留 |
| `feat/v02-reading-ui` | `b9dee91d35a7ab6c8b3d49618c97cf6195f25e99` | 头可达；历史保留 |
| `feat/v02-shadcn-shell` | `e38ebd67cd7aefffd1f4de3b23d0d9d9c55b51c6` | 头可达；历史保留 |
| `fix/acceptance-hide-console` | `a31b02c41aa62bb81ee009d562df9118ffa875ce` | 头可达；历史保留 |
| `fix/attempt-ordering` | `347d61a2d0ce5dbac604425475614b5b7862466b` | 头可达；历史保留 |
| `fix/backend-identity-reuse` | `9292efe104e30de3cd0e03bd55f9d9ec5e2ccfea` | 头可达；历史保留 |
| `fix/cloud-alpha-readiness-20261023` | `05f2349d0b6c6459bd472514e4a327eadd9a4475` | 头可达；历史保留 |
| `fix/credential-target-binding` | `51e7d42dad5d17d79e2ed58a02f1b9229e8369f1` | 头可达；历史保留 |
| `fix/d0-learning-map-content-truthfulness-v1` | `db5581c03d12da990b516ecbd7acb1ab939198bb` | 头不可达；保留并按内容评估 |
| `fix/issue-8-dpapi-credentials` | `0835aad48b7fb2a8d742cd6330edc44eb98a60ce` | 头可达；历史保留 |
| `fix/phase4c-prompt-contract` | `b443274223192e5349cb745616262cdb8807533b` | 头可达；历史保留 |
| `fix/question-admission-contract` | `39e0e181ae2f2f0b2f0b60ee089180179844ae86` | 头可达；历史保留 |
| `fix/revert-agent-architecture` | `23fde84eee0e1e8fa6263e6acb36874b26b5c8ba` | 头不可达；保留并按内容评估 |
| `fix/single-agent-default` | `4d04d636e7a85f8372d708ea5a84c65a8743722e` | 头不可达；保留并按内容评估 |
| `fix/sprint2-ui-convergence-20261015` | `fd864f3791335768f0f0216dee91c7167c0323a1` | 头可达；历史保留 |
| `fix/v02-backend-identity` | `82e05a0a980f7fba661346a9f7003175180c5383` | 头不可达；保留并按内容评估 |
| `fix/v02-learning-correctness` | `c43ba44af2eef779e89b08f00fbe2995c057d630` | 头可达；历史保留 |
| `fix/v02-learning-entry` | `301e225f04b5fb499a9b2687d3dcc0ab7c099fa9` | 头可达；历史保留 |
| `fix/v02-shadcn-foundation` | `12cab1df5e7801f99b12b02df09e29198d95a9f4` | 头不可达；保留并按内容评估 |
| `governance/codex-native-defaults` | `129cd0fbf8ac883a1725bf123f05b3824ab7db33` | 头不可达；保留并按内容评估 |
| `governance/codex-native-defaults-clean` | `f6d41d48d4146a35bbceb58ce1a085482672335c` | 头可达；历史保留 |
| `main` | `0e24bb01d10f9db7f4e0b8205212460a49b16b1c` | 头可达；历史保留 |
| `validation/pr21-frontend-gate` | `05d3e326cf5531e9b3a8296a9089f013f8cbaa81` | 头不可达；保留并按内容评估 |
| `validation/pr21-frontend-gate-v3` | `f8b8342444d6e9a5ca27b857a3a1d7a1ce3c8644` | 头不可达；保留并按内容评估 |
| `validation/pr21-frontend-gate-v4` | `41ebbe048eacd379aec2e9b376daed83ceee9597` | 头不可达；保留并按内容评估 |
| `validation/pr21-frontend-gate-v5` | `19ea4d3fbdfcf66d685d3fcb9c425927f78b349d` | 头不可达；保留并按内容评估 |
| `wip/zhifan-main-uncommitted-20261015` | `6339fa455a88510373df3f51ce385906095b4d96` | 头不可达；保留并按内容评估 |

## 遗留与后续

- R1-005/R1-014 的产品语义仍未决定。
- 具体学习侧栏、专注视图、OpenUI 场景及完整笔记交付切片按 UX 原型收敛。
- 独立代码候选、本机工作和其他分发渠道未在本次治理中验收；不批量合并或清理。
- 未来如设置分支保护，应先核对现有检查覆盖、运行结果和仓库权限，避免把不存在的检查设成阻断；本轮未实施。
