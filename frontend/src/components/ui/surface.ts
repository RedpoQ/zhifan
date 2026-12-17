/**
 * 内容面的层级（单一所有者）。
 *
 * 内容卡共用两级，外加一个无边框扁平变体，规则写在这里：页面与组件只引用这些常量，不再各自拼
 * `rounded-card border border-[var(--border)] bg-white shadow-card` 这类字面值。
 * 之前的问题正是每个 section 都长成同一个圆角、同一道阴影的重复卡片，读起来像
 * 一套默认 SaaS 卡片。现在靠三组 design token 把主/次分开：
 *
 * | 维度 | 主层级 `SURFACE_SECTION` | 次层级 `SURFACE_BLOCK` |
 * | --- | --- | --- |
 * | 圆角 | `rounded-panel`（16px） | `rounded-card`（12px） |
 * | 底色 | `bg-card`（白，压住页面底色） | `--surface-soft`（浅底，靠色阶分层） |
 * | 阴影 | `shadow-card`（抬起 1px） | 无阴影 |
 *
 * 边框刻意保持同一档（1px / `--border`）：页面底色 `--app-bg` 本身就很浅，
 * 再把次层级的边框调浅会让提示条、错误条这类块在页面底色上几乎看不见——
 * 那几条正是最需要被注意到的内容。层级差异交给圆角、底色与阴影。
 *
 * 内边距也刻意不在这里：主/次两种面的留白按内容走（`px-5 py-5` / `p-4` / `p-6`），
 * 写进常量会和调用点已有的 `p-*` 打架。字号与色值仍只由 `styles/tokens.css` 与
 * `styles/globals.css` 定义，这里只出现 token 名，不出现色值或 px 字面量。
 */

/** 主层级：页面分区、整页面板，以及工作区里唯一的那块内容。 */
export const SURFACE_SECTION =
  'rounded-panel border border-[var(--border)] bg-card shadow-card'

/** 桌面首页与浏览列表沿用主层级底色，使用 12px 圆角与轻分隔线。 */
export const SURFACE_GROUP =
  'rounded-card border border-[var(--border-soft)] bg-card shadow-card'

/** 次层级：分区内部的块——工具条、列表条目、提示条、汇总卡。不用阴影。 */
export const SURFACE_BLOCK =
  'rounded-card border border-[var(--border)] bg-[var(--surface-soft)]'

/**
 * 无边框扁平表面：已经嵌在容器（阅读区、侧栏）里的内容块。
 * 与 `SURFACE_BLOCK` 同圆角同底色，只是不画边框——再叠一条边线就会出现
 * 「框里套框」。阅读出处卡这类内容用它，不再各自拼字面值。
 */
export const SURFACE_FLAT = 'rounded-card bg-[var(--surface-soft)]'
