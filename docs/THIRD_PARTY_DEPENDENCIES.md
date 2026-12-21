# 第三方依赖与离线资产记录

状态：ACTIVE

本文件记录随应用离线分发的第三方前端依赖与字体/样式资产，供依赖版本与许可证核对。
已接入的依赖必须精确锁定版本、保留上游许可证，并随应用同源打包（无 CDN、无远程字体）。

## KaTeX

| 项目 | 记录 |
| --- | --- |
| 依赖 | `katex` |
| 版本 | `0.19.1`（`frontend/package.json` 精确锁定，`frontend/package-lock.json` 记录 integrity） |
| 许可 | MIT（Copyright (c) 2013-2020 Khan Academy and other contributors；上游 `LICENSE` 随 npm 包分发，位于 `frontend/node_modules/katex/LICENSE`） |
| 用途 | 应用内 Markdown 数学公式的本地离线排版（行内与块级） |
| 入口 | `frontend/src/components/ui/math-katex.ts` 导入 `katex` 与 `katex/dist/katex.min.css` |
| 离线资产 | `katex/dist/katex.min.css` 引用的 `katex/dist/fonts/KaTeX_*.woff2` / `.woff` / `.ttf`（20 个字体家族 × 3 种格式，共 60 个文件）全部由 Vite 同源打包；样式里的字体地址是相对路径，不含外部域名 |
| 运行时边界 | `trust: false`、`output: 'html'`、`throwOnError: true`；不执行公式中的脚本、不生成链接、不加载远程资源；应用 CSP 的 `font-src 'self'` 维持不变 |
| 传递依赖 | `commander` `15.1.0`（MIT），由 KaTeX npm 包为 CLI 声明；应用运行时不导入它，只随 lockfile 记录 |

验证方式：

```bash
# 版本 / 许可 / 本地字体资产由定向测试核对
bash scripts/verify.sh frontend --test src/components/ui/math-katex.test.tsx
```

- 导出页（默认浏览器打开的生成式 HTML）受冻结预览 CSP 限制，不加载 KaTeX 字体或样式；
  公式改为安全的语义 HTML 文本替代，见 [EXPLAINER_HTML_EXPORT.md](EXPLAINER_HTML_EXPORT.md)。

## Mermaid（受控隔离图解）

| 项目 | 记录 |
| --- | --- |
| 依赖 | `mermaid` |
| 版本 | `13.0.0`（`frontend/package.json` 精确锁定，`frontend/package-lock.json` 记录 integrity；新增 38 个 lockfile 条目均为 `13.0.0` 的 `@mermaid-js/*` 传递包） |
| 许可 | MIT（Copyright (c) 2014 - 2026 Knut Sveidqvist；上游 `LICENSE` 随 npm 包分发，位于 `frontend/node_modules/mermaid/LICENSE`）；`THIRD_PARTY_NOTICES` 记录随包分发的 BSD-3-Clause 组件（d3-sankey 等）声明 |
| 用途 | 可选的受控 Mermaid 文本 DSL 图解（flowchart / sequenceDiagram），只经显式组件入口使用，不替换既有结构化 `openui.diagram` 渲染 |
| 包体积 | `mermaid@13.0.0` unpacked 16,729,535 bytes；随包 `dist/mermaid.min.js` 2,661,855 bytes；安装后 `node_modules/mermaid` 约 18 MiB，`@mermaid-js/*` 依赖约 20 MiB（本机 worktree 安装副本） |
| 入口 | `frontend/src/components/workspace-host/mermaid/MermaidDiagramBlock.tsx`（显式导入）；契约 `frontend/src/lib/workspace/mermaid/contract.ts`；隔离 Worker `frontend/src/lib/workspace/mermaid/mermaid-render.worker.ts`；后端契约 `backend/app/services/mermaid_diagram_contract.py` |
| 运行时边界 | 强制 `securityLevel: 'stricter'`、`deterministic: true`、`linkSchemes: []`；渲染在独立 Web Worker 中执行，宿主以 `postMessage` 传源码并设 4000 ms 超时；不访问 CDN/网络、不放开外部链接/图片/字体 |
| 输入限制 | 源码长度 ≤ 4000 字符；节点 ≤ 40；边/消息 ≤ 80；嵌套 ≤ 8；标签 ≤ 120 字符；只接受 flowchart/graph 与 sequenceDiagram 子集；禁止 `%%{...}%%` directive、front matter、点击/链接、外部 URL/scheme、HTML/XML 标记、图片/CSS/字体资源、危险配置与事件属性；失败返回显式诊断码 |
| 输出与失败回退 | 布局步数 ≤ 200000；输出 SVG 字符串 ≤ 120000 字符；再检查无脚本/外链/图片/非本地 `url()`；超时、Worker 异常、超限或非法输入立即终止 Worker 并降级为文字替代，不阻塞宿主 |
| 能力注册 | `visual_capability_routing.py` 注册 `mermaid.diagram`（needs `flowchart_diagram`/`sequence_diagram`/`relationship_diagram`，`schema_ref` 为 `mermaid_text_dsl_v1`）；不可用或受限时按 `openui.diagram` → `explainer.static_svg` → `explainer.steps` → `openui.markdown`/`text.markdown` 回退 |

验证方式：

```bash
bash scripts/verify.sh changed --base main
bash scripts/frontend-node.sh ./node_modules/.bin/vitest run src/lib/workspace/mermaid src/components/workspace-host/mermaid
```

## Vega-Lite / Vega / vega-interpreter

| 项目 | 记录 |
| --- | --- |
| 依赖 | `vega-lite` `6.5.0`、`vega` `6.4.3`、`vega-interpreter` `2.3.3`（`frontend/package.json` 精确锁定，`frontend/package-lock.json` 记录 integrity） |
| 许可 | 三者均为 BSD-3-Clause（Copyright (c) 2015, University of Washington Interactive Data Lab；上游 `LICENSE` 随 npm 包分发于各包目录） |
| 包体积 | 安装目录占用（含类型与 sourcemap 文件的开发/离线引用体积，`du -sb frontend/node_modules/<包>` 测得）：`vega-lite` 5,940,557 字节、`vega` 3,738,386 字节、`vega-interpreter` 50,609 字节 |
| 传递依赖 | 本次 lockfile 新增 79 个包，全部由 lockfile 固定 integrity：MIT 17、ISC 27、BSD-3-Clause 34、Unlicense 1；不通过 CDN 或运行时联网获取 |
| 用途 | 可选的受控声明式图表：后端校验 Vega-Lite JSON 子集，前端用 AST 解释器离线渲染为静态 SVG；仅显式入口调用，不接默认讲解写路径、不替换既有 diagram/步骤/OpenUI 渲染 |
| 后端契约 | `backend/app/services/vega_lite_contract.py::validate_vega_lite_spec`；能力 `vega_lite.chart`，`schema_ref=vega_lite_controlled_subset`，回退 `explainer.static_svg` → `explainer.steps` → `text.markdown` |
| 前端入口 | `frontend/src/lib/visual/vega-lite-renderer.ts`（`renderVegaLiteOffline`、`createOfflineVegaLoader`）与 `frontend/src/components/ui/vega-lite-chart.tsx`（`VegaLiteChart`） |
| 运行时边界 | `vega.parse(..., { ast: true })` + `View({ expr: expressionInterpreter })`，表达式遍历 AST，不调用 `Function` 构造函数/`eval`；只接受内联 `data.values` 或 `datasets`，拒绝 `data.url`、图片、`href`、`signal`/`params`/`expr`、`calculate`/`lookup`/`sequence` 与未知键；自定义 loader 的 `load`/`sanitize`/`http`/`file` 全部拒绝并阻止任何网络或本地文件读取；渲染结果再做静态 SVG 安全校验（无 script/foreignObject/image/link/事件属性/外部引用），组件用 `data:image/svg+xml` 同源图片呈现（应用 CSP `img-src 'self' data:` 已允许），不引入内联脚本或新 CSP 放行 |
| 资源上限 | `spec` ≤ 32768 字节；JSON 节点 ≤ 4000；递归深度 ≤ 24；数据行数 ≤ 200；单字段 ≤ 64 列；字符串 ≤ 4000 字符；组合嵌套 ≤ 8；transform ≤ 16 条；后端与前端防护保持同一组上限（后端为权威校验） |
| 失败回退 | 校验/编译/渲染失败或越界均返回 `{status: 'fallback', reason, message, textAlternative}`，组件显示文字替代与原因标记 `data-fallback-reason`，不抛宿主错误；文字替代可由调用方提供，否则从标题/描述/mark/字段/行数确定性生成 |
| 验证方式 | `bash scripts/verify.sh frontend --test src/lib/visual/vega-lite-renderer.test.ts --test src/components/ui/vega-lite-chart.test.tsx`；后端 `bash scripts/verify.sh backend --test tests/test_vega_lite_contract.py` |

规范化黄金快照位于 `frontend/src/lib/visual/fixtures/bar-chart.golden.svg`；同一 spec 的离线渲染输出可逐字节复现。

## 后端确定性计算内核（离线）

首批确定性计算内核以固定精确版本随 `backend/pyproject.toml` 声明，并安装在每个 worktree 独立的
`backend/.venv` 中（`uv pip install`）。它们只在离线纯函数内核里使用，不联网、不调用模型、不写库，
也不暴露任意表达式执行。

| 依赖 | 精确版本 | 许可以及许可文件 | 安装体积（`backend/.venv/lib/python3.12/site-packages`） | 用途 |
| --- | --- | --- | --- | --- |
| `sympy` | `1.13.3` | BSD-3-Clause（`sympy-1.13.3.dist-info/LICENSE`） | 约 42 MiB | 符号求导、化简、方程求解内核 |
| `mpmath` | `1.3.0`（SymPy 传递依赖） | BSD-3-Clause（`mpmath-1.3.0.dist-info/LICENSE`） | 约 4 MiB | SymPy 数值后端，应用不直接导入 |
| `numpy` | `2.2.6` | BSD-3-Clause（`numpy-2.2.6.dist-info/LICENSE.txt`） | 约 35 MiB + `numpy.libs` 约 27 MiB | 数组运算与线性代数内核 |
| `scipy` | `1.15.3` | BSD-3-Clause（`scipy-1.15.3.dist-info/LICENSE.txt`） | 约 97 MiB + `scipy.libs` 约 27 MiB | 数值积分内核 |

- 便携运行时：`scripts/portable_python_runtime.py` 的排除表不再丢弃 `numpy`/`scipy`
  （它们已进入 `backend/pyproject.toml` 的生产依赖闭包，且被 `backend/app` 的计算内核导入），
  便携包会随应用一起携带这四个包；`polars` 等其它无关数据栈仍按原表丢弃。
- 入口：`backend/app/services/compute_kernel_registry.py::invoke_kernel` 校验输入后在子进程
  (`app.services.compute_kernel_worker`) 执行单个内核并施加墙钟超时；`compute_kernel_routing.py::invoke_routed_kernel`
  经能力路由选中 `compute.*` 能力，能力缺失或内核失败显式降级为步骤/文字。
- 许可注意：SciPy/NumPy 的二进制 wheel 还捆绑 OpenBLAS（BSD-3-Clause-Attribution）、
  libgfortran（GPL-3.0-with-GCC-exception）与 libquadmath（LGPL-2.1-or-later），完整文本见
  对应 `LICENSE.txt`；这些只是随 wheel 分发的运行时库，未修改也未单独链接到应用源码。
- 验证方式：

```bash
cd backend && .venv/bin/python -m pytest \
  tests/test_compute_kernel_contract.py tests/test_compute_kernel_routing.py \
  tests/test_visual_capability_routing.py -q
```

- 本次候选测试记录：见本 PR 的验证输出（新增内核契约/黄金用例/越界/超时/确定性与路由测试，
  全部零模型、零网络、零真实数据目录写入，使用 `tmp_path` 与仓库外子进程）；L3/L4 学习效果
  `NOT RUN`（本票不评估学习成效）。
