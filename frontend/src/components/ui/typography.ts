/**
 * 标题层级（单一所有者）。
 *
 * 卡片标题此前跨页两套：概览用 `text-base`、目标用 `text-lg`，复习与设置又是
 * 各自写的 `text-base font-semibold text-[var(--ink)]` —— 同一屏里同级的卡标题
 * 不一样大，改一处就多一处漂移（`.logs/AUDIT_UX_20261112.md` V5）。
 *
 * 现在只有两档，样式写在这里，页面不再自己拼类名：
 * - `CARD_TITLE`：卡片与分区的标题（h2），16px / 600，字号来自 `--text-card-title`；
 * - `SUBSECTION_TITLE`：一张卡内部的小节标题（h3），14px / 600，与控件层正文同档。
 *
 * 页面标题（h1，30px）不在这里：它是 `components/ui/page-header.tsx` 的
 * `PageHeader`，页面标题的唯一所有者。
 */

/** 卡片 / 分区标题（h2）。 */
export const CARD_TITLE = 'text-card-title font-semibold text-[var(--ink)]'

/** 卡片内部的小节标题（h3）：比卡标题小一档，靠字重和上间距分层。 */
export const SUBSECTION_TITLE = 'text-sm font-semibold text-[var(--ink)]'

/**
 * 紧凑工作台顶栏标题（h1）：用于驻留在 TopNav（36px 级高度）内的工作台页头。
 * 窄屏 16px、桌面 18px，与 14px 正文和 12px 元数据（rev.x / 徽标）保持清晰层级，
 * 同时不会撑破紧凑顶栏行高。
 */
export const WORKBENCH_HEADER_TITLE = 'text-base font-semibold leading-snug tracking-tight text-[var(--ink)]'
export const WORKBENCH_HEADER_TITLE_DESKTOP = 'text-lg font-semibold leading-tight tracking-tight text-[var(--ink)]'
