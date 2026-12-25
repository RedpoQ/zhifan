/**
 * 路由切换后的滚动复位。
 *
 * 唯一滚动所有者是外壳的中央列（`main#main-content`，见 `layout/AppShell`）：
 * 文档本身不滚动，侧栏/顶栏/Agent 也不随内容滚动。因此这里**不能**动
 * `window.scrollTo`——那会去操作一个不再滚动的对象，看起来"生效"只是巧合。
 *
 * 本轮只做**复位**，不做恢复：没有跨路由的滚动历史，也没有前进/后退还原。
 * 要加恢复时，恢复点必须挂在同一个元素上（中央列），而不是文档。
 */

import { useEffect, type RefObject } from 'react'

/** 把中央列的滚动位置归零。元素还没挂载时是安全的空操作。 */
export function resetScrollTop(element: HTMLElement | null | undefined): void {
  if (!element) return
  element.scrollTop = 0
}

/**
 * 路由键（`location.pathname`）变化后复位中央列滚动位置。
 *
 * `ref` 指向中央列本身；组件重渲染不会重建它，所以不需要额外的依赖。
 */
export function useRouteScrollReset(ref: RefObject<HTMLElement | null>, routeKey: string): void {
  useEffect(() => {
    resetScrollTop(ref.current)
  }, [ref, routeKey])
}
