# 生成式 HTML 预览：交给默认浏览器

本文是「学习线程图解导出 → 系统默认浏览器打开」这条桌面能力的技术边界说明。
它只覆盖 **生成式（generated）HTML**：由前端模板确定性产出的单页文档，不是用户文件、
不是任意 URL，也不是通用打开器。

## 1. 结论（TL;DR）

| 问题 | 结论 |
| --- | --- |
| HTML 谁生成 | 前端模板（`buildStudyThreadExplainerHtml`）：静态骨架 + 逐字段 `escapeHtml` 插值 |
| 渲染进程给壳什么 | **只有 HTML 文本**。没有 path / URL / 文件名参数 |
| 壳把文件写哪 | `app_cache_dir()/explainer-preview/zhifan-explainer-<sha256前32hex>.html` |
| 文件是否持久事实 | **否**。缓存投影，有界保留 8 个，可随时重建 |
| 是否新增宿主权限 | **否**。不新增绑定/ACL，不改应用 CSP，不用前端 shell 能力 |
| 壳怎么打开 | 宿主自己的 opener（`desktop/internal/preview/open_*.go`）：Windows 走系统默认程序关联、Linux `xdg-open`、macOS `open`；不是通用 shell |
| 文档被谁约束 | 两层：落盘前 **静态白名单结构校验**（标签/属性/样式/实体），落盘时壳再**注入固定 CSP meta**（`default-src 'none'` + `style-src 'unsafe-inline'` + `form-action/base-uri 'none'`），在真实浏览器里真正拦住任何请求与脚本 |
| 结构校验 | 宿主的白名单解析器（标签 / 属性 / 样式 / 实体四层），失败即拒绝 |
| 浏览器构建 | 退化为本地下载（`Blob`），没有壳就没有应用缓存 |

## 2. 历史边界：为什么不用旧 Tauri 壳的 shell 插件能力

`tauri-plugin-shell` 已经注册在 `lib.rs`（`tauri_plugin_shell::init()`），但它暴露给渲染进程的
JS `open` 需要 capabilities 里一条**通用 URL/路径 scope**（比如允许 `https?://.*` 或文件路径），
那等于把「打开任意东西」交给 WebView。本能力只需要「打开我自己刚写的那一个文件」。

因此：

- 宿主只绑定这一个命令所需的窗口标题能力（`desktop/service.go` 的 `Desktop.SetWindowTitle`），没有 ACL 层需要新增；
- 渲染进程走绑定命令 `open_generated_html_preview`，参数只有 HTML；
- 壳内部只在拿到**自己刚写入并二次校验过的**路径后调用平台 opener（`desktop/internal/preview/open_*.go`）。

这一段原先是「不引入 `tauri-plugin-opener`」的论证。Tauri 退役后它不再有对象：宿主的 opener
（`desktop/internal/preview/open_*.go`）只为这一个自产文件存在，参数是已校验的路径，
没有通用 shell 面。等实际需要「打开用户文件/外链」时再单独评估，届时也应各自走独立的最小权限切片，
而不是把一个通用 open 借给预览用。

Windows 语义确认（`open` 5.x + `shellexecute-on-windows`，由 shell 插件启用）：
`that_detached` 走 `ShellExecuteExW`，`lpFile` 是路径本身，**不拼接 shell 字符串**，
所以路径里的空格/引号不会变成命令注入，也不会残留浏览器子进程句柄（detached）。

## 3. 边界（壳侧五层）

实现：`desktop/internal/preview/preview.go`（落盘与打开、预览 CSP 注入）、
`desktop/internal/preview/validate.go`（白名单结构校验）。这两件事原先是 Tauri 壳的两个
Rust 模块，随 #653 退役，行为与拒绝集在 Go 侧由 `internal/preview` 的测试钉住。

1. **参数面**：命令签名 `open_generated_html_preview(app, html)`。没有路径、没有 URL、
   没有文件名。目标路径由壳决定，文件名由内容摘要决定，因此不存在穿越或指定目标。
2. **体量与保留**：单文档 ≤ 4 MiB（`MaxArtifactBytes`，前端有同名常量做快速预判，
   宿主是权威）；目录里只保留最近 8 个受管文件（`MAX_RETAINED_ARTIFACTS`），
   只删除自己的命名模式（`zhifan-explainer-<32 hex>.html` 与其 `.tmp` 暂存件），
   目录里其它文件/子目录一律不动。写入是「暂存 → 原子改名 → 再清理」，
   同内容重复点击不会重写；长度不符的半截文件会被重新写入。
3. **结构白名单**：文档必须是模板能产出的静态子集。危险面直接不在白名单里——
   `<script>` / `<iframe>` / `<object>` / `<embed>` / `<link>` / `<img>` / `<form>` /
   `<input>` / `<base>` / `<svg>` / `<a>` / `<video>` / `<audio>` / `<template>` /
   `<math>`；属性表里没有 `on*`、没有 `style=`、没有 `href`/`src`/`http-equiv`/`srcdoc`；
   `<meta>` 只允许 `charset=utf-8` 与 `name=viewport|description`；`<style>` 块禁止
   `url(`、`@import`、`expression(`、`javascript:`、`-moz-binding`、反斜杠转义与 `<`；
   文本与属性值只允许 `escapeHtml` 产出的五个实体（`&amp; &lt; &gt; &quot; &#39;`），
   注释与处理指令一律拒绝。任何一条不满足 → `EXPLAINER_HTML_NOT_GENERATED`（fail closed）。

   **联调补充（2026-11-18）**：单页图解的「迁移题参考解」用 `<details><summary>` 折叠区呈现，
   这两枚标签已进入白名单（`explainer_html::allowed_attributes`，只带 `class`/`id`/`role`/`aria-*`）。
   `open` **不在**属性表里，所以结构层只接受**未展开**的形状；参考解是否出现仍由页面判定
   （只有该迁移题已交卷时才把 `reference` 传给模板）。两侧同时有回归：
   `desktop/internal/preview/validate_test.go` 的
   `TestCollapsedReferenceSolutionShapeIsAccepted` ／ `TestEachRejectionNamesTheRuleThatFired`
   （`open` → `attribute`）。
4. **打开前二次校验**：把待打开路径与预览目录同时 `canonicalize`，要求父目录一致、
   文件名匹配受管模式。缓存目录里被塞进符号链接或手工文件时不会被当成预览目标。
5. **注入固定 CSP meta（壳生成，渲染进程无法提供）**：落盘的文档在 `<head>` 的**第一个子元素**
   位置被插入
   `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'" />`
   （`explainer_artifact::PREVIEW_CSP` / `PREVIEW_CSP_META_TAG`）。
   这一层是**运行时**边界：结构校验只能让产物“形状小”，但 CSS 仍有不写 `url(` 的资源引用
   （`image-set("https://…" 1x)`、`@font-face{src:…}`、`@import` 的变体、将来的新属性），
   而产物是被**用户真实浏览器**以 `file://` 打开的，桌面 WebView 的 CSP 管不到它。
   `default-src 'none'` 一次性关掉了 img/font/connect/script/frame/object 全部回退，
   `style-src 'unsafe-inline'` 是唯一放开（模板的内联 `<style>`），`form-action` / `base-uri` 锁死导航类旁路。
   渲染进程**无法**自带策略：白名单属性表里没有 `http-equiv`，自带会被拒绝（否则会出现第二个策略）。
   主窗口没有应用级 CSP 注入（当前 MyGo pin 不提供 CSP 配置），所以这条「预览不能污染应用 CSP」
   的等式门禁随 Tauri 一起退场；预览文档自己的 meta 由 `validate.go` 拒绝渲染进程自带的第二个策略。


**缺口（#653 记录）**：桌面窗口级 CSP（原 `tauri.conf.json` 的 `app.security.csp`）目前在 Go 宿主上
没有载体。预览文档的 CSP meta 仍然生效且被测试钉住；应用窗口本身的内容策略要等宿主侧补上一次
响应头或等 MyGo 提供配置项。这一段必须写在这里，而不是让门禁红着没人知道。

另外 `explainer_html` 的 CSS 禁用词已包含 `image-set(` 与 `src:`，作为形状层的第二道；但**CSP 才是权威**，
它不依赖任何关键词枚举。

这份白名单是**形状契约**，不是 sanitizer：它不修复、不改写文本，只回答「这是不是模板能产出的东西」。
模板侧若要新增标签/属性（例如 `<a>` 或内联 `style`），必须同时改 `explainer_html.rs` 的表，
并有负向单测证明新面仍然可控。

### 3.1 历史方案评估：为什么不把模板搬到 Rust（Tauri 时期）

考虑过两种更强绑定的方案，本次都不采用：

| 方案 | 结论 | 理由 |
| --- | --- | --- |
| 模板在 Rust 生成（前端只传结构化数据 JSON） | 不采用 | 模板要用到线程/检查点/草稿/挑战的数据形状，属于前端领域模型；搬进 Rust 会形成第二份模板，任何文案与样式调整都要跨语言改两遍，长期必然漂移 |
| Rust 与 TS 共用一个模板文件（如 mustache 资产） | 不采用 | 需要引入模板引擎依赖并定义上下文序列化契约，等于把「渲染」变成跨语言协议；而本次风险来自**打开面**，不是渲染面 |
| 前端模板 + Rust 白名单结构校验（本方案） | 采用 | 模板唯一来源不变；壳提供可证伪的结构边界，漂移时 fail closed。代价：模板新增标签/属性需要同步改 Rust 表（有测试与文档提醒） |

## 4. 要不要存「独立 HTML artifact」？——不存

**决策**：不把生成的 HTML 作为业务数据落库或写入数据根，只在应用缓存里留内容定址的投影文件。

权衡：

| 维度 | 不存（现状） | 存成 artifact（未采用） |
| --- | --- | --- |
| 事实一致性 | HTML 是 `documents/notes/checkpoints/challenge` 的确定性函数，随数据自动新鲜 | 快照会随笔记 revision 前进而过期，需要失效策略与「这是第几版」的展示 |
| 生命周期 | 缓存目录有界（8 个）、无迁移、删了可重建 | 新增一类持久事实：目录布局、配额、备份/恢复、迁移、清理入口 |
| 用户预期 | 点「打开」= 看一眼；要留档用浏览器「另存为 / 打印成 PDF」 | 会承诺「导出的文件永远在」，但其实与原始数据脱钩 |
| 隐私 | 生成的 HTML 可能含学习内容，缓存文件仅在本机应用缓存；不自动上传 | 同上，但多一份长期驻留副本 |
| 复杂度 | 旧 Tauri 壳侧约 200 行 + 白名单（历史方案） | 需要新表/目录所有者、备份口径、AGENTS §6 跨资源一致性规则 |

失效边界：如果将来产品需要「交付/归档一份图解给外部」（例如发给老师），那是一次**独立的导出产物**
设计（用户选择位置、显式命名、可能加密/脱敏），必须重新走跨资源写入与备份合同，不能拿这个缓存目录顶替。

## 5. 联调点（供页面接线工位）

本 worktree 只交付「Go/MyGo 宿主 + 桌面客户端 + 适配接口」；页面接入由联调工位完成，联调点只有一个函数：

```ts
// frontend/src/lib/desktop-api.ts —— 唯一宿主绑定出口（G9）
openGeneratedHtmlPreview(html: string): Promise<{ fileName: string; bytes: number }>
canOpenGeneratedHtmlPreview(): boolean
class GeneratedHtmlPreviewFailure extends Error { code: GeneratedHtmlPreviewErrorCode }

// frontend/src/lib/explainer-export.ts —— 唯一交付面判定
exportExplainerHtml({ html, title }): Promise<
  { surface: 'browser'; fileName: string; bytes: number } | { surface: 'download'; fileName: string }
>
downloadExplainerHtml(html: string, fileName: string): void
explainerDownloadFileName(title?: string | null): string
```

页面侧的改动就是把现在内联的 `Blob + a.click()` 换成一次调用，并按 `outcome.surface` 给提示：

```ts
const outcome = await exportExplainerHtml({ html: buildStudyThreadExplainerHtml(bundle), title: bundle.thread.title })
// desktop: 已在默认浏览器打开；browser: 已开始下载
```

失败处理：`catch (error)` 里判断 `error instanceof GeneratedHtmlPreviewFailure`，
用 `error.code` 选文案（`EXPLAINER_HTML_TOO_LARGE` / `EXPLAINER_PREVIEW_UNAVAILABLE` 等），
并可直接调用 `downloadExplainerHtml(html, explainerDownloadFileName(title))` 作为手动回退——
**不要**在页面里判断 `isTauri`，也不要自己 `fetch`/`invoke`。

按钮只在渲染完成后可点（HTML 由 `buildStudyThreadExplainerHtml` 同步生成，本身无 IO）；
建议同一次点击只调用一次 `exportExplainerHtml`，重复点击是幂等的（同内容不重写文件）。

## 6. 验证

### 6.1 自动化（本 worktree 实跑）

```bash
# 宿主（Go）：白名单 + 落盘/保留/打开目标边界（preview + open）
cd desktop && go test ./internal/preview
# 前端：交付面选择与失败回退
cd frontend && npx vitest run src/lib/explainer-export.test.ts src/lib/desktop-client
```

- `explainer_html_guard`：模板形状的正向样本（含真实 `<style>` 块与转义文本）+ 23 条负向样本
  （远程资源、导航、表单、内联事件、`meta refresh`、实体走私、注释、CSS `url()`/`@import`/转义等）
  逐条断言拒绝，并抽查拒绝原因码。
- `generated_html_preview`：空/超限、非模板形状、内容定址命名（**名字与磁盘字节一致**）、幂等重写与半截文件修复、
  保留上限只删受管文件、暂存件宽限、`canonicalize` 后拒绝目录外/符号链接目标、错误码与文案无路径；
  以及**落盘内容**：CSP meta 是 `<head>` 第一个子元素、全文档只有一条策略、
  四种 directive 齐全且无 `script-src`/通配/远程源；带 `http-equiv` 的渲染进程文档与缺 `<head>` 的文档被拒。
- `explainer-preview-contract.test.ts`：命令参数只有 `{ app, html }`、命令已注册、
  壳内没有 `Command::new`/`file://`/`http(s)://` 拼接、上限常量两端一致、白名单里没有危险标签与属性、
  `PREVIEW_CSP` 的四条 directive 与注入点、主 WebView CSP 未被污染。

### 6.2 真实浏览器调用（需要桌面实机）

宿主单测**不**启动浏览器（CI 不能弹窗），所以「用户点一下真的会打开默认浏览器」必须在桌面实机验证。
本 worktree 的实际执行情况分两段：

**已执行（开发机 WSL/Linux，验证 launcher 语义）**：用与 shell 插件相同的 `open` 5.3.5 +
`shellexecute-on-windows` 特性写了一个一次性探针（临时目录里的独立 crate，不入库），对一个形状相同的
`zhifan-explainer-*.html` 调用 `open::that_detached`：`RESULT: launcher spawned`；但同一文件手工执行
该 crate 在 Linux 上的实际候选 `gio open <file>` 返回
`Failed to find default application for content type 'text/html'`（exit 2），即**本机没有注册 text/html
处理程序，窗口不会真的出现**。这暴露了一条平台差异（见 §6.3），也是 Windows 实机必须补验的原因。

**已执行（真实浏览器，验证 CSP 效果）**：用 ignore 测试把真实落盘文档写到自己的临时目录，
再交给 Chromium 加载该文件：

```bash
cd desktop && go test ./internal/preview -run TestStoredDocumentStartsWithTheShellCSPMeta -v
```

然后用该枚举加载刚才的文件（本机用 Windows Chrome headless；WSL 自带的 Playwright Chromium 缺
`libnspr4` 起不来）：在**副本**里分别注入内联 `<script>`、`<link rel=stylesheet href=https://…>`、
`<script src=https://…>`、`<img src=https://…>`、`<iframe src=https://…>` 与
`<style>.x{background-image:image-set("https://…" 1x)}</style>`，观察控制台：

| 注入面 | Chrome 实际输出（节选） | 结果 |
| --- | --- | --- |
| 内联 `<script>` 改 title | title 与 `body` 属性均未变化 | 未执行 |
| `<link rel=stylesheet>` | `Loading the stylesheet 'https://example.com/probe.css' violates … "style-src 'unsafe-inline'" … The action has been blocked.` | 拦截 |
| `<script src>` | `… violates … "default-src 'none'" … blocked.` | 拦截 |
| `<img src>` | `… violates … "default-src 'none'" … blocked.` | 拦截 |
| `image-set("https://…" 1x)` | `Loading the image 'https://example.com/probe-image-set.png' violates … "default-src 'none'" … blocked.` | 拦截（评审指出的绕过面） |
| `<iframe src>` | `Framing 'https://example.com/' violates … "default-src 'none'" … blocked.` | 拦截 |

即：请求在浏览器发出去之前就被拒，不依赖关键词枚举，也不依赖渲染进程自觉。

**未执行（Windows 桌面实机点击链路）**：当前环境无 Windows 桌面会话，以下步骤留待 Windows 主机。
运行前先读 §6.2.2（数据隔离到底靠哪个环境变量）—— 旧版本文用的 `ZHIFAN_DATA_DIR` **不存在**，
代码里没有任何地方读取它。

Windows（Go 宿主）：

1. `pwsh.exe -File desktop/scripts/smoke-windows.ps1 -Mode release`（交叉编译出
   `desktop/build/zhifan-desktop-release.exe` 并开一个真实窗口；只想拿 exe 时用
   `cd desktop && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -o build/zhifan-desktop-release.exe .`）；
2. 按 §6.2.2 设好 `ZHIFAN_REPO_ROOT` / `ZHIFAN_IPC_DATA_DIR`（必要时 `ZHIFAN_PYTHON_PATH`）后再启动 exe，
   并确认新的数据根里真的长出了 `index\zhifan.sqlite3`；
3. 在应用里创建一个学习线程，点击「导出 / 打开图解」→ 断言：默认浏览器新开一个标签页并渲染图解；
4. 再点一次 → 同一内容不新增文件；连续生成 10 个不同图解 → 缓存目录只剩 8 个
   `zhifan-explainer-*.html`（`%LOCALAPPDATA%\com.zhifan.desktop\cache\explainer-preview`）；
5. 把默认浏览器关联临时改成不存在的程序再点一次 → `ShellExecuteExW` 失败应转成
   「无法在默认浏览器中打开图解预览」提示，且页面可用下载回退，不崩溃、不写坏文件。

#### 6.2.1 Windows 实机构建条件核实（2026-11-18，BLOCKED；Tauri 时代的历史记录）

> **当前状态（#653）**：下面这份阻塞记录已经不成立。Go 宿主是纯 Go、无 cgo，
Windows 二进制由 WSL 交叉编译（`GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build
-trimpath`），不需要 MSVC、cargo 或 tauri CLI。保留原文只作历史证据；
当天的探测命令与结论不再代表现在的构建路径。

按“不装依赖、不改共享环境”的约束，只做了只读探测（全部从 WSL 发起，未写入任何既有目录）：

| 条件 | 探测命令 | 结果 |
| --- | --- | --- |
| Windows cargo/rustc | `cmd.exe /c "where cargo & where rustc & where link & where cl"` | cargo/rustc ✓（宿主已有 rustup/cargo 安装）；`link`/`cl` 找不到 |
| MSVC 编译器/链接器 | `where cl.exe`、`where link.exe` | “用提供的模式无法找到文件”（**无**） |
| VS C++ 工作负载 | `vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationVersion` | 空（无实例） |
| VS 安装目录内容 | `ls "C:\Program Files (x86)\Microsoft Visual Studio\2022"` | 只有 installer 残留（`Assets`/`Feedback`/`InstallCleanup.exe`…），无 `VC/Tools/MSVC` |
| Windows SDK | `ls "C:\Program Files (x86)\Windows Kits\10\Lib"` | ✓ `10.0.26100.0`（只有库，无编译器） |
| rustup 工具链 | `ls %USERPROFILE%\.rustup\toolchains` | `stable-x86_64-pc-windows-gnu`（默认）、`-msvc`（无 linker 可用） |
| WebView2 运行时 | `ls "C:\Program Files (x86)\Microsoft\EdgeWebView\Application"` | ✓ `157.0.4341.60`（`msedgewebview2.exe`） |
| 可写临时目录 | 在宿主临时目录新建 `zhifan-132-win-probe-<ts>` 并写入 `write-check.txt` | ✓ 可写（一次性目录，未动任何既有路径） |
| tauri CLI 原生包 | `ls frontend/node_modules/@tauri-apps/` | 只有 `cli-linux-x64-gnu`；Windows 构建需 `npm ci` 装 Windows 包 = **装依赖，禁用** |
| Windows cargo 缓存 | 列 `%USERPROFILE%\.cargo\registry\cache\` | 有部分 crate 缓存，但不能假定与 `Cargo.lock` 的包集一致；不完整就不能承诺离线构建 |

结论：**isolated no-bundle 构建/预览 smoke 不可执行**，阻塞条件是 **MSVC C++ 构建工具
（`cl.exe`/`link.exe`）缺失**；WebView2、Windows cargo、可写临时目录均具备。
未尝试的替代路径及原因：

- **GNU 工具链**（宿主机另有一个 mingw gcc，rustup 默认为 windows-gnu）：能绕开 MSVC，但不回答本仓库
  定义的 Windows 门禁（`docs/TEST_GATE.md` 写明 MSVC + `cargo-windows-msvc.ps1`），且需要把 crate 与 `dist` 拷到
  Windows 临时目录并让 cargo 解包全部依赖 —— 要么下载（装依赖，禁用），要么写共享 cargo 缓存（改共享环境，禁用）。
- **npm 侧构建**：`npm run tauri build` 在 Windows 需要 Windows 原生 tauri CLI 包，本机 `node_modules` 只有 Linux 包。

解除阻塞所需（需在具备条件的主机上做，不由本工位安装）：Visual Studio Build Tools 的
“使用 C++ 的桌面开发”工作负载（MSVC v143 + Windows SDK），或一台已能跑通
`src-tauri/scripts/cargo-windows-msvc.ps1` 的 Windows 主机；然后按上面 1–5 步用专用临时数据验证。

#### 6.2.2 实机 smoke 的数据/状态隔离（Tauri 时期历史核对）

**先纠个错**：旧版本文里写的 `ZHIFAN_DATA_DIR` **不存在**，全仓没有任何读取点（`rg ZHIFAN_DATA_DIR` 只命中
本文）。真正存在的是 `ZHIFAN_IPC_DATA_DIR`。

| 杠杆 | 代码事实 | 能不能隔离 |
| --- | --- | --- |
| `ZHIFAN_IPC_DATA_DIR` | `backend/app/ipc_worker.py` 的 `_install_test_data_dir()`（注释明说“Production never sets it”）读取它，把 `database.get_default_data_dir()` 改为 `<dir>`、`get_default_database_path()` 改为 `<dir>\index\zhifan.sqlite3` | ✔ **只**重定向业务数据根（documents/index）；文档 sidecar 与 SQLite 都在其下 |
| 环境是否会传到 worker | `desktop/internal/worker/worker.go` 的 `Spec.Environment()`：宿主环境 `mergeEnv` 之后只**追加** `ZHIFAN_DESKTOP_MODE=1`（以及测试用的 `ZHIFAN_IPC_DATA_DIR`），没有清空环境，所以 worker 继承桌面进程的整个环境 | ✔ 在启动 exe 前设置即生效（不是宿主特意转发，而是不清环境） |
| `ZHIFAN_REPO_ROOT` | `desktop/internal/worker/worker.go` 的 `findBackend()` 先看它（要求 `<root>\backend\app\ipc_worker.py` 存在），否则从 cwd 逐级向上找 `backend/` | 必需：产物 exe 在 `desktop\build` 下，否则会报 “backend dir not found” |
| `ZHIFAN_PYTHON_PATH` | `findPython()`：先看它，再找内置 runtime（`.portable-python` / `portable-python`）；只有显式 `ZHIFAN_HOST_MODE=dev` 才继续回落 `<backend>\.venv`（`bin/python`、`Scripts\python.exe`）与 PATH 的 `python3`/`python`。release/缺省只接受显式变量或内置 runtime，否则报 `python executable not found: set ZHIFAN_PYTHON_PATH`（`desktop/internal/worker/worker.go`） | 可用它覆盖解释器；release/便携包缺内置运行时时**不会**走 .venv/PATH，而是按名失败 |
| `USERPROFILE` | Rust 的 `user_home_dir()` 直接读它来定位 `<home>\.zhifan\window-state.json`；后端配置/凭据目录走 `app/services/config_dir.py`（`config.json` + `secrets.json` + `agent-providers\`），取 `<home>\.zhifan` | ✔ 把它指向一个临时目录可隔离配置/密钥/窗口几何（不加则动真实 `~/.zhifan`）。
注意两边行为不同：Rust 用 `USERPROFILE`，失败才用 `HOMEDRIVE`+`HOMEPATH`；CPython 3.12 `ntpath.expanduser` 只要 `USERPROFILE` **存在就直用**（不检查目录是否存在）。**把 `USERPROFILE` 删掉不再能把后端配置引到别处**：后端会问 Windows 要当前用户的 Profile 目录（`SHGetKnownFolderPath(FOLDERID_Profile)`），仍落在真实 `~/.zhifan`，于是隔离必须靠设置（而不是删除）这个变量 |
| `%LOCALAPPDATA%\com.zhifan.desktop\{logs,cache}` | Tauri 的 `app_log_dir()` = `dirs::data_local_dir()/identifier/logs`、`app_cache_dir()` = `dirs::cache_dir()/identifier`；而 `dirs-sys 0.5.0` 在 Windows 上走 `Shell::FOLDERID_LocalAppData`（`known_folder_local_app_data()`） | ✖ 不会被上面任何一个变量重定向：smoke 会往真实诊断日志追加事件行，并可能新增 `cache\explainer-preview` 缓存文件（都是应用自有、有界、可按时间识别后自行删除） |
| WebView 用户数据 / localStorage | Tauri 按标识符管理的 `EBWebView` 目录 | ✖ 同上，不受这些变量影响 |

可操作命令（Windows `cmd`，全新临时目录）：

```bat
:: 0) 一次性准备（全部在你自己新建的临时目录里）
set SMOKE=<自建临时目录>\zhifan-132-smoke
mkdir "%SMOKE%\data"
mkdir "%SMOKE%\home"
set ZHIFAN_REPO_ROOT=<本工位绝对路径，必须含 backend\app\main.py>
set ZHIFAN_IPC_DATA_DIR=%SMOKE%\data
set USERPROFILE=%SMOKE%\home
:: release/no-bundle 产物必须指定 python；debug 构建可略过
:: （路径不存在就换成该主机自己的 Windows venv / portable runtime，见下方注意）
set ZHIFAN_PYTHON_PATH=%ZHIFAN_REPO_ROOT%\backend\.venv\Scripts\python.exe

:: 1) 基线：证明没碰仓库里的正式数据
if exist "%ZHIFAN_REPO_ROOT%\data\index" dir "%ZHIFAN_REPO_ROOT%\data\index" > "%SMOKE%\before.txt"

:: 2) 启动 no-bundle 构建
start "" "%ZHIFAN_REPO_ROOT%\desktop\build\zhifan-desktop-release.exe"

:: 3) 断言隔离真的生效（必须看到新文件，而不是只有空目录）
dir "%ZHIFAN_IPC_DATA_DIR%\index\zhifan.sqlite3"
:: 配置/密钥/窗口几何应落在临时 home 下
if exist "%SMOKE%\home\.zhifan" dir "%SMOKE%\home\.zhifan"

:: 4) 事后比对：仓库正式数据没有新增/变化
if exist "%ZHIFAN_REPO_ROOT%\data\index" dir "%ZHIFAN_REPO_ROOT%\data\index" > "%SMOKE%\after.txt"
fc "%SMOKE%\before.txt" "%SMOKE%\after.txt"
```

补充注意（避免误读）：

- **Python 解释器必须是 Windows 侧可用的**：本 worktree 的 `backend/.venv` 是 Linux venv（`bin/python`），
  在 Windows 上不可用；`ZHIFAN_PYTHON_PATH` 要指向该主机自己创建的 `backend\.venv\Scripts\python.exe`
  或随包 `backend\.portable-python\python.exe`。创建 Windows venv 等于装依赖，**不在本工位职责内**，
  也是当前环境无法完成的一步（见 §6.2.1）。
- 后端进程的 **CWD** 是 `backend/`（宿主指定），所以后端即使没有 `ZHIFAN_IPC_DATA_DIR` 也会把数据写进仓库
  `data/`；要验证隔离，就看 `%ZHIFAN_IPC_DATA_DIR%\index\zhifan.sqlite3` 而不是看 CWD。
- 不要把 `ZHIFAN_IPC_DATA_DIR` 指回仓库 `data/`，也不要在同一个临时目录里跑第二个正式实例。
- 若只是想确认「数据根被重定向」，不需要 GUI，也**不需要 Windows**：
  `SMOKE=$(mktemp -d) && ZHIFAN_IPC_DATA_DIR="$SMOKE/data" bash scripts/backend-python.sh -m app.ipc_worker`
  （worker 等 stdin 帧；用 ctrl+c 或空行退出）。本工位已实跑过一次（2026-11-18）：生成
  `<tmp>/data/index/zhifan.sqlite3`、`<tmp>/data/documents/`、`<tmp>/data/wrong_questions/`，
  启动日志里 `document startup recovery` 正常，随后因 stdin 非 JSON 帧退出（exit 4）。
- 与 Windows 无关、也不在本轮验证范围内的一点：宿主「环境是否能传到 worker」是从
  `desktop/internal/worker/worker.go` 的 `Spec.Environment()` 读出来的（只追加、不清空），
  **未在 Windows 实机跑过**。

### 6.3 已知边界（非目标）

- **平台差异**：Windows 走 `ShellExecuteExW`，缺少文件关联时会返回错误，命令据此返回
  `EXPLAINER_PREVIEW_UNAVAILABLE`；Linux/macOS 走 detached launcher（`xdg-open`/`gio`/`open`），
  `that_detached` 只报告 launcher 进程是否启动成功，**不保证**桌面真的打开了窗口（本机实测见 §6.2）。
  因此页面必须保留「下载」作为用户可见的退路，不能把「命令返回成功」当成「用户一定看到了浏览器」。
- 不提供「选择保存位置」「另存为」：那属于用户文件写入，需要独立的文件对话框与权限切片。
- 不打开 `https://` 外链、不打开用户文件、不做「用指定浏览器打开」。
- 不清理历史缓存之外的东西：预览目录里非本模块命名的文件永远不动。
- 缓存目录里的旧预览在应用退出后**不会**主动删除（下次写入时按保留上限回收）；用户可随时手删。

### 6.4 离线真机验证基线与视觉评审（#1114，L1/L2）

模板产物的离线真机基线由 Playwright 驱动本机已安装 Chromium 运行（不下载浏览器、不访问外网）：

```bash
bash scripts/frontend-node.sh node scripts/explainer-export-baseline.mjs
```

脚本默认打开模板夹具 `desktop/internal/preview/testdata/study-thread-explainer.html`，在离线上下文
与请求拦截下断言：零外部请求/失败请求、零脚本与资源元素、关键结构与转义内容在场、两个固定视口
无溢出/无重叠、可见文本 WCAG AA 对比度达标、截图尺寸与绘制稳定。产物只写
`.logs/explainer-export-baseline/<run-id>/`（`evidence.json`、`report.md`、截图与失败快照）。
纯逻辑回归在 `frontend/src/lib/study-thread/explainer-export-baseline.test.ts`。
反模板、层级、对比、可读性与文字替代的人工/自动复核项见
[EXPLAINER_HTML_VISUAL_REVIEW.md](EXPLAINER_HTML_VISUAL_REVIEW.md)。截图哈希只作本次运行内的
可重复证据，不承诺跨平台像素一致；L3 真实模型质量与 L4 真人学习成效为 `NOT RUN`。
