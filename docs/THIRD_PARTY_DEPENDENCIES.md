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
