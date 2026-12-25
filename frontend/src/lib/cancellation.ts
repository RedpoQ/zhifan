/**
 * 取消的唯一形状。
 *
 * 「调用方自己取消了这次请求」在两条传输上都必须长得一样：浏览器直连时 `fetch` 被
 * `AbortController` 取消，抛出 `DOMException('AbortError')`；桌面端走 IPC，Rust 以
 * `IPC_CANCELLED` 结束这次调用。上层（`lib/agent/session-store.ts`、页面）只做一次
 * 判定，所以两条传输必须产出同一个形状——否则「取消」会被当成真错误写进界面状态
 * （快速切换学习线程时预览被清空、显示一句「请求已取消」并挡住发送）。
 *
 * 为什么用 `DOMException` 而不是自定义类：`fetch` 已经这样抛，调用方（含依赖
 * `AbortError` 名称的第三方运行时）不需要认识第三种错误类型。
 */

/** 取消时的默认文案。只用于诊断；取消不该走到用户可见的错误分支。 */
export const REQUEST_CANCELLED_MESSAGE = '请求已取消'

/** 一次取消的统一形状：与 `fetch` abort 完全相同。 */
export function requestCancelledError(message?: string): DOMException {
  return new DOMException(message ?? REQUEST_CANCELLED_MESSAGE, 'AbortError')
}

/** 「这是取消，不是失败」的判定：全仓只此一处认这个形状。 */
export function isCancellation(reason: unknown): boolean {
  return reason instanceof DOMException && reason.name === 'AbortError'
}
