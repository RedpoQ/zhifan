# B04 100 场景扩展第一批记录（#933）

- 基线：`e712774a`，分支 `feat/b04-100-scenarios`。
- 范围：固定 100 场景清单（`backend/tests/explainer_b04_100_scenarios.py`）、23 个新增 2D 固定 fixture 与测试（`backend/tests/explainer_b04_100_fixtures.py`、`backend/tests/test_explainer_b04_100_scenarios.py`），复用 #911 的 11 个既有 fixture 与既有受限模板/冻结脚本/修订所有者。
- 边界：不调用真实模型 provider；真实模型盲评与 95% 对标目标为 `NOT RUN`，本轮不宣称达成 100 场景盲评或 95%；不新增运行库、不开放任意脚本/CSP、不做 3D；#04 单摆连续动画/拖拽保持 `NOT RUN`；不改前端业务行为、schema、迁移、题面判定或修订逻辑。

## 1. 固定 100 场景分布与覆盖数

| 类别 | 目标数 | 已有确定性 fixture 覆盖 | 仅声明 shape（无 fixture） | 含降级/限制原因 | 其中 `steps` 降级 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 数学 | 12 | 5 | 2 | 5 | 5 |
| 几何 | 8 | 3 | 2 | 3 | 3 |
| 物理 | 10 | 3 | 7 | 1 | 0 |
| 算法 | 10 | 6 | 2 | 2 | 2 |
| 网络 | 10 | 2 | 8 | 0 | 0 |
| 数据库 | 6 | 4 | 1 | 1 | 1 |
| 生化 | 8 | 3 | 4 | 1 | 1 |
| 人文 | 6 | 1 | 1 | 4 | 4 |
| 语言 | 6 | 3 | 1 | 2 | 2 |
| 经济 | 4 | 3 | 1 | 0 | 0 |
| 多轮 | 10 | 10 | 0 | 0 | 0 |
| 沉淀复习 | 10 | 10 | 0 | 1 | 0 |
| 合计 | 100 | 53 | 29 | 20 | 18 |

已覆盖的 53 个场景引用 34 个固定 fixture（23 个新增 + 11 个 #911 既有）；「多轮」「沉淀复习」两类复用同一批固定场景 fixture，不代表 53 个互不相同的图。表中「仅声明 shape（无 fixture）」的 29 条只在清单里声明了受限模板子形态，没有补 scene/fixture，也没有合同校验，未验证其实际可表达。

## 2. 受限模板 2D 子形态覆盖

| 子形态 | 固定 fixture（含 #911） | 确定性断言 |
| --- | --- | --- |
| relation 多曲线/图例/交点 | `math_exp_vs_quadratic`、`math_linear_system`、`relation_supply_demand`、`relation_two_keypoints` | 图例两条曲线、交点文本 `x = 4, y = 6` / `x = 3, y = 3`、滑块改变后主曲线与交点移动、对照曲线不变 |
| relation 单曲线/滑块对齐/裁剪 | `relation_quadratic_clip`、`relation_phase_slider`、`physics_projectile`、`physics_constant_velocity`、`physics_pendulum_static`、`bio_enzyme_michaelis`、`bio_ph_activity`、`econ_demand_curve`、`econ_compound_interest` | 读数初值、`min/max/step/value` 对齐、曲线路径变化、复位、静态单摆无动画控件 |
| vector 2D | `vector_deg_negative`、`vector_rad_zero`、`math_complex_vector`、`geo_quadrant_vector` | 模长/atan2 角度（deg 与 rad）、负分量与象限、零向量箭头折叠、复位 |
| process 旧 steps 与 states | `process_legacy_cache`、`net_tcp_handshake`、`net_dns_recursive`、`db_commit_rollback`、`bio_central_dogma`、`lang_dialogue_turns`、`human_causal_chain` | 进度 `0 / N`、消息可见性、状态卡、自环 `rna→rna`、步进/重置 |
| process modes | `process_modes_join`、`db_isolation_modes` | 模式切换重置到第 0 步、上限随模式步数变化、`aria-pressed`、旧模式消息隐藏 |
| trace 指针/区间/高亮 | `trace_binary_search_legacy`、`algo_selection_sort`、`lang_sentence_structure` | 指针/徽标/高亮随步骤移动、区间矩形变化 |
| trace 数组与 swap | `trace_swap_only`、`trace_array_first`、`algo_bubble_pass`、`algo_dp_stairs`、`lang_word_order_swap` | swap 真实交换数组、首步显式 array 覆盖初始元素、每步数组重写、快照摘要包含当前数组 |

## 3. 清单

### 3.1 需降级或带明确限制原因（20 条）

| id | 类别 | 题目 | 目标形态 | reason | 说明 |
| --- | --- | --- | --- | --- | --- |
| math_integral_area | 数学 | 定积分与面积 | steps | `capability:no-region-shading` | 模板块只画曲线，不能填充不等式或定积分区域 |
| math_sequence_limit | 数学 | 数列极限 | steps | `capability:discrete-sequence` | relation 只能画连续 y=f(x) 曲线，不能画离散点列 |
| math_normal_distribution | 数学 | 正态分布曲线 | steps | `template:formula-functions` | 公式 DSL 只有 sin/cos/sqrt/abs 与 + - * / ^，没有 exp/log/tan |
| math_inequality_region | 数学 | 不等式区域 | steps | `capability:no-region-shading` | 模板块只画曲线，不能填充不等式或定积分区域 |
| math_polar_curve | 数学 | 极坐标与参数方程 | steps | `capability:no-parametric-curve` | relation 只接受 y=f(x)，没有参数方程或极坐标 |
| geo_circle_tangent | 几何 | 圆与切线 | steps | `capability:no-circle-primitive` | 模板块没有圆与切线图元 |
| geo_pythagoras | 几何 | 勾股定理 | steps | `capability:no-polygon-drawing` | relation/vector 没有三角形或多边形图元 |
| geo_similar_triangles | 几何 | 相似三角形比例 | steps | `capability:no-polygon-drawing` | relation/vector 没有三角形或多边形图元 |
| phys_pendulum_static | 物理 | 单摆周期静态曲线 | relation | `capability:no-continuous-animation` | 运行时没有连续时间动画或拖拽；#04 单摆保持 NOT RUN |
| algo_bfs | 算法 | 广度优先搜索 | steps | `capability:no-graph-topology` | trace 只画数组单元与指针，没有图节点与边拓扑 |
| algo_dijkstra | 算法 | 最短路径 | steps | `capability:no-graph-topology` | trace 只画数组单元与指针，没有图节点与边拓扑 |
| db_bplus_index | 数据库 | B+ 树索引查找 | steps | `capability:no-tree-topology` | 模板没有树或层级布局图元 |
| bio_diffusion | 生化 | 分子扩散浓度梯度 | steps | `capability:no-particle-animation` | 模板没有粒子或连续扩散动画 |
| human_dynasty_timeline | 人文 | 朝代时间线 | steps | `capability:no-timeline-visual` | 模板没有时间轴图元，只能降级为分步文字 |
| human_literary_structure | 人文 | 起承转合结构 | steps | `capability:no-timeline-visual` | 模板没有时间轴图元，只能降级为分步文字 |
| human_art_periods | 人文 | 艺术流派时间线 | steps | `capability:no-timeline-visual` | 模板没有时间轴图元，只能降级为分步文字 |
| human_civilization_compare | 人文 | 文明维度对比 | steps | `capability:no-comparison-table` | 模板没有表格或多维对比图元 |
| lang_tense_timeline | 语言 | 时态时间轴 | steps | `capability:no-timeline-visual` | 模板没有时间轴图元，只能降级为分步文字 |
| lang_morpheme_split | 语言 | 词根词缀拆解 | steps | `capability:no-tree-topology` | 模板没有树或层级布局图元 |
| rv_pendulum_static_snapshot | 沉淀复习 | 单摆静态曲线快照沉淀 | relation | `capability:no-continuous-animation` | 运行时没有连续时间动画或拖拽；#04 单摆保持 NOT RUN |

其中 18 条 `shape=steps` 为能力外降级为分步文字并保留明确 reason；`phys_pendulum_static` 与 `rv_pendulum_static_snapshot` 只保留静态 `T(L)` 曲线，连续动画/拖拽仍 `NOT RUN`。

### 3.2 仅声明 shape/受限模板子形态、未补固定 fixture 且未验证实际可表达（29 条）

以下 29 条仅在 `explainer_b04_100_scenarios.py` 中声明了目标 shape（受限模板子形态），没有固定 fixture，也没有 scene 合同校验，因此**未验证其实际可表达**；测试只校验 shape 属于已登记形态，不校验场景合同。

- 数学（2）：`math_amplitude_period` 三角函数振幅与周期（relation）、`math_derivative_tangent` 导数与切线斜率（relation）
- 几何（2）：`geo_line_slope` 直线斜率与截距（relation）、`geo_two_lines` 两直线交点（relation）
- 物理（7）：`phys_wave_superposition` 波的双曲线叠加（relation）、`phys_hooke` 胡克定律（relation）、`phys_ohm` 欧姆定律（relation）、`phys_shm` 简谐振动位移与时间（relation）、`phys_newton_second` 牛顿第二定律（relation）、`phys_rc_charging` RC 充放电曲线（relation）、`phys_free_fall` 自由落体（relation）
- 算法（2）：`algo_linear_search` 顺序查找指针（trace）、`algo_insertion_sort` 插入排序（trace）
- 网络（8）：`net_tcp_teardown` TCP 四次挥手（process）、`net_http_request` HTTP 请求响应（process）、`net_tls_handshake` TLS 握手（process）、`net_arp_resolve` ARP 地址解析（process）、`net_congestion_window` 拥塞窗口慢启动（relation）、`net_cache_ttl` HTTP 缓存 TTL 模式（process）、`net_load_balancer` 负载均衡转发（process）、`net_cdn_origin` CDN 回源（process）
- 数据库（1）：`db_deadlock_wait` 锁等待与死锁（process）
- 生化（4）：`bio_cellular_respiration` 细胞呼吸三阶段（process）、`bio_photosynthesis` 光合作用光反应暗反应（process）、`bio_blood_glucose` 血糖调节餐后运动模式（process）、`bio_action_potential` 动作电位曲线（relation）
- 人文（1）：`human_argument_structure` 论证前提与结论（process）
- 语言（1）：`lang_pitch_contour` 语调曲线（relation）
- 经济（1）：`econ_marginal_analysis` 边际成本与收益（relation）

### 3.3 已有固定 fixture 覆盖的场景（53 条）

- 数学（5）：`math_exp_vs_quadratic`→`math_exp_vs_quadratic`、`math_linear_system`→`math_linear_system`、`math_complex_vector`→`math_complex_vector`、`math_quadratic_curve`→`relation_quadratic_clip`、`math_sine_phase`→`relation_phase_slider`
- 几何（3）：`geo_quadrant_vector`→`geo_quadrant_vector`、`geo_vector_components`→`vector_deg_negative`、`geo_vector_zero`→`vector_rad_zero`
- 物理（3）：`phys_projectile`→`physics_projectile`、`phys_constant_velocity`→`physics_constant_velocity`、`phys_pendulum_static`→`physics_pendulum_static`
- 算法（6）：`algo_binary_search`→`trace_binary_search_legacy`、`algo_bubble_pass`→`algo_bubble_pass`、`algo_quick_partition`→`trace_swap_only`、`algo_selection_sort`→`algo_selection_sort`、`algo_dp_stairs`→`algo_dp_stairs`、`algo_array_rewrite`→`trace_array_first`
- 网络（2）：`net_tcp_handshake`→`net_tcp_handshake`、`net_dns_recursive`→`net_dns_recursive`
- 数据库（4）：`db_join_modes`→`process_modes_join`、`db_isolation_modes`→`db_isolation_modes`、`db_commit_rollback`→`db_commit_rollback`、`db_cache_read_write`→`process_legacy_cache`
- 生化（3）：`bio_enzyme_michaelis`→`bio_enzyme_michaelis`、`bio_ph_activity`→`bio_ph_activity`、`bio_central_dogma`→`bio_central_dogma`
- 人文（1）：`human_causal_chain`→`human_causal_chain`
- 语言（3）：`lang_sentence_structure`→`lang_sentence_structure`、`lang_word_order_swap`→`lang_word_order_swap`、`lang_dialogue_turns`→`lang_dialogue_turns`
- 经济（3）：`econ_supply_demand`→`relation_supply_demand`、`econ_demand_curve`→`econ_demand_curve`、`econ_compound_interest`→`econ_compound_interest`
- 多轮（10）：`mt_quadratic_revision`→`relation_quadratic_clip`、`mt_sine_phase_revision`→`relation_phase_slider`、`mt_supply_demand_revision`→`relation_supply_demand`、`mt_join_modes_revision`→`process_modes_join`、`mt_cache_revision`→`process_legacy_cache`、`mt_vector_revision`→`vector_deg_negative`、`mt_binary_search_revision`→`trace_binary_search_legacy`、`mt_quick_sort_revision`→`trace_swap_only`、`mt_array_revision`→`trace_array_first`、`mt_vector_rad_revision`→`vector_rad_zero`
- 沉淀复习（10）：`rv_quadratic_snapshot`→`relation_quadratic_clip`、`rv_phase_snapshot`→`relation_phase_slider`、`rv_supply_snapshot`→`relation_supply_demand`、`rv_join_snapshot`→`process_modes_join`、`rv_cache_snapshot`→`process_legacy_cache`、`rv_vector_snapshot`→`vector_deg_negative`、`rv_binary_search_snapshot`→`trace_binary_search_legacy`、`rv_swap_snapshot`→`trace_swap_only`、`rv_two_keypoints_snapshot`→`relation_two_keypoints`、`rv_pendulum_static_snapshot`→`physics_pendulum_static`

### 3.4 不可表达能力缺口汇总

- `capability:no-region-shading`（2）：模板块只画曲线，不能填充不等式或定积分区域
- `capability:discrete-sequence`（1）：relation 只能画连续 y=f(x) 曲线，不能画离散点列
- `capability:no-parametric-curve`（1）：relation 只接受 y=f(x)，没有参数方程或极坐标
- `capability:no-circle-primitive`（1）：模板块没有圆与切线图元
- `capability:no-polygon-drawing`（2）：relation/vector 没有三角形或多边形图元
- `capability:no-continuous-animation`（2）：运行时没有连续时间动画或拖拽；#04 单摆保持 NOT RUN
- `capability:no-graph-topology`（2）：trace 只画数组单元与指针，没有图节点与边拓扑
- `capability:no-tree-topology`（2）：模板没有树或层级布局图元
- `capability:no-particle-animation`（1）：模板没有粒子或连续扩散动画
- `capability:no-timeline-visual`（4）：模板没有时间轴图元，只能降级为分步文字
- `capability:no-comparison-table`（1）：模板没有表格或多维对比图元
- `template:formula-functions`（1）：公式 DSL 只有 sin/cos/sqrt/abs 与 + - * / ^，没有 exp/log/tan

## 4. 确定性测试与可复现命令

- 清单结构：100 条、类别分布与去重、每个 fixture 引用存在且形态匹配、每个降级 reason 属于登记表、`steps` 必须带 reason。
- 23 个新增 fixture：合同往返、确定性渲染、`html_contains`/`html_excludes`、经既有 service 生成 `demoShape` 且无降级 reason。
- 运行时交互（Node 冻结脚本）：逐 fixture 断言交互前后读数/文本/属性、变化与未变化节点、快照摘要。
- 降级 reason：7 组非法场景变体覆盖 `relation:plot`、`relation:keypoints`、`relation:readouts`、`vector:vector`、`process:steps`、`trace:elements`、`trace:steps`，断言降级为 `steps`、reason 精确保留、缓存回读不丢失。
- 多轮：10 条「多轮」场景逐一走生成 v1 → 编辑 v2 → 恢复 v3 → 修订 `[1,2,3]` 与旧版可读；冲突/篡改继续复用 #911 既有所有者用例。
- 沉淀复习：10 条「沉淀复习」场景逐一断言冻结脚本发出 `zhifan:explainer:snapshot`，标题、步骤标签、文本与 markdown 一致。

```bash
bash scripts/backend-python.sh -m pytest \
  tests/test_explainer_b04_100_scenarios.py \
  tests/test_explainer_b04_2d_samples.py \
  tests/test_explainer_generic_contract.py \
  tests/test_explainer_generic_render.py \
  tests/test_explainer_generic_document.py \
  tests/test_interactive_explainer_generic_service.py \
  tests/test_artifact_revisions.py -o addopts= -q
bash scripts/verify.sh changed --base $(git rev-parse origin/main)
```

验证日志按仓库约定写入 `.logs/`（每次运行的 `head_tree=` 以当次日志记录为准，不引用未跟踪的日志文件路径）。

## 5. 未覆盖项、与 100 场景/95% 目标的差距及下一批建议

- 100 场景清单已固定为 100 条并校验分布；其中 **53 条**有确定性 fixture 与测试覆盖，**29 条**仅在清单中声明 shape/受限模板子形态、尚未补 scene/fixture，**未验证实际可表达**，**20 条**带明确降级/限制 reason（18 条降级 `steps`，2 条单摆静态关系）。因此不能把「清单 100 条」表述成「100 场景全部可视化通过」，也不能把 29 条声明当作已验证可表达。
- 真实模型盲评、真实桌面/WebView2 验收、3D、#04 单摆连续动画/拖拽均为 `NOT RUN`；95% 对标目标没有实测比例，不宣称达成。
- 未覆盖能力缺口：输入模板没有区域填充、时间轴、树/图拓扑、表格、粒子/连续动画、圆/多边形图元；公式 DSL 仅 `sin/cos/sqrt/abs` 与 `+ - * / ^`。这些缺口按既有路线保持降级或 `NOT RUN`，不伪造控件或动画。
- 下一批建议：优先补 29 条仅声明 shape（未补 fixture、未验证实际可表达）场景的固定 fixture（relation 15、process 12、trace 2），重点是网络协议与数据库多模式预设、物理常用关系曲线；随后再评审是否需要时间轴/树/表格等新模板能力；真实模型 L3 盲评需另行授权并单独记录，不与本轮确定性 Mock 混算。
