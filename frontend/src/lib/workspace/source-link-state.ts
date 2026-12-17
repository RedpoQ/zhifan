/**
 * 「这一条来源能不能回到阅读位置」的判定与真实措辞 —— **唯一所有者**。
 *
 * 两处排版差别很大，但判定与句子必须只有一份：
 * - `components/workspace-host/SourceBar.tsx`：跨视图的整条（笔记 / 复习 / 阅读原本都用它）；
 * - `components/workspace-host/adapters/reading/ReadingContextRow.tsx`：阅读标签那行 32px
 *   的上下文（长句折进默认折叠的 `ⓘ`）。
 *
 * 三种真实情况（`DECISION_UX_DIRECTION.md` §8 D-4）：
 * - 有真实路由且宿主有 Router → 一个回看链接，旁边声明它只用于回看；
 * - 有路由但宿主没有 Router → 说「当前渲染宿主没有路由」，不说「没有路由可去」；
 * - 没有回看路由 → 由调用方给真实原因（例如「只有文档级定位，没有单元定位」），
 *   缺省说「这一条来源没有可回看的阅读位置」。
 *
 * 不放在组件文件里：那个文件只导出组件才能过 `react-refresh/only-export-components`；
 * 也不属于组件状态，属于纯派生（同 `lib/workspace/next-step.ts` 的形态）。
 */

const DEFAULT_NOT_LINKABLE = '这一条来源没有可回看的阅读位置'
const NO_ROUTER_REASON = '当前渲染宿主没有路由，无法跳转'
const LINK_REASON = '仅陈述来源：链接只用于回到这次的阅读位置，不代替导航。'

export function sourceBarLinkState(input: {
  /** 宿主是否在 `RouterProvider` 之内（`useInRouterContext()`）。 */
  inRouter: boolean
  /** 这次的阅读位置；空表示没有可回看的位置。 */
  to?: string | null
  /** 缺 `to` 时的真实原因。 */
  notLinkableReason?: string | null
}): { linkable: boolean; reason: string } {
  const target = (input.to ?? '').trim()
  const linkable = target.length > 0 && input.inRouter
  const notLinkableText = (input.notLinkableReason ?? '').trim().replace(/[。]+$/, '')
  const reason = linkable
    ? LINK_REASON
    : target.length > 0
      ? `仅陈述来源，不可点击：${NO_ROUTER_REASON}。`
      : `仅陈述来源，不可点击：${notLinkableText || DEFAULT_NOT_LINKABLE}。`
  return { linkable, reason }
}
