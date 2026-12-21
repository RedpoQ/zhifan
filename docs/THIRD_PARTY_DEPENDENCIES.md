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
