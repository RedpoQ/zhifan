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
