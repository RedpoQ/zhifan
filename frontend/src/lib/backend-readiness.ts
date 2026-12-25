/**
 * 数据请求闸门：窗口可以先打开，后端不一定已经就绪。
 *
 * 桌面启动门（`AppStartupGate`）是**唯一写入者**，它把「本地服务还没就绪 / 已就绪 /
 * 启动失败」这一件事写成唯一的状态；`transport` 的每一次业务请求都先在这里等一个
 * 结论，而不是直接打出去拿到一个注定失败的网络错误。
 *
 * 为什么放在 transport 而不是各页面：未就绪时窗口里已经有外壳，任何组件（含将来的
 * 后台恢复逻辑）都可能提前发请求，闸门只有在**统一 client** 这一层才拦得住全部。
 *
 * 默认值是 `ready`：浏览器构建（没有启动门）与所有既有调用都保持不变，只有桌面
 * 启动门挂载后才会把它推成 `pending`。
 */

import { requestCancelledError } from './cancellation'
import { REQUEST_BUDGET_MARGIN_MS } from './request-timeouts'
import { START_TIMEOUT_MS } from './desktop-startup'

export type BackendReadiness = 'pending' | 'ready' | 'failed'

/** 启动失败时排队请求的结束方式：一句可执行的话，不是网络错误原文。 */
export const BACKEND_NOT_READY_MESSAGE = '本地服务未能就绪，请重试启动后再操作。'

/**
 * 排队请求等结论的上限。
 *
 * 结论本该在启动门自己判超时时就写下来（`desktop-startup.ts::START_TIMEOUT_MS`，
 * 15 s）。这道上限覆盖的是「启动门没写结论」：它被卸载、没再次挂载，或有人重新把
 * 状态推回 `pending`。没有它，排队请求会永远挂在等待里（#511）。取超时值加一个传输
 * 余量，正常路径永远走不到它。
 */
export const BACKEND_READY_WAIT_MS = START_TIMEOUT_MS + REQUEST_BUDGET_MARGIN_MS

let readiness: BackendReadiness = 'ready'

interface Waiter {
  resolve: () => void
  reject: (error: Error) => void
  detach: () => void
}

const waiters = new Set<Waiter>()

export function getBackendReadiness(): BackendReadiness {
  return readiness
}

/**
 * 写入就绪结论。`pending` 之后的第一次结论（`ready` / `failed`）会一次性释放
 * 全部排队请求：就绪则按原顺序发出，失败则用同一条可执行错误结束，不会有人
 * 永远挂在等待里。
 */
export function setBackendReadiness(next: BackendReadiness): void {
  if (readiness === next) return
  readiness = next
  if (next === 'pending') return

  // 先清空再释放：释放过程中（例如 flush 里同步发起的下一个请求）不会再排队等待。
  const settled = [...waiters]
  waiters.clear()
  for (const waiter of settled) {
    waiter.detach()
    if (next === 'ready') {
      waiter.resolve()
    } else {
      waiter.reject(new Error(BACKEND_NOT_READY_MESSAGE))
    }
  }
}

/**
 * 等到后端就绪；就绪后立即返回。调用方的 `signal` 被取消时结束等待，不发出请求；
 * 超过 {@link BACKEND_READY_WAIT_MS} 还没有结论时同样结束，用同一条可执行错误，
 * 不让调用方无上限地等下去。
 */
export function awaitBackendReady(signal?: AbortSignal): Promise<void> {
  if (readiness === 'ready') return Promise.resolve()
  if (readiness === 'failed') return Promise.reject(new Error(BACKEND_NOT_READY_MESSAGE))
  if (signal?.aborted) return Promise.reject(requestCancelledError())

  return new Promise<void>((resolve, reject) => {
    let timer: ReturnType<typeof setTimeout> | undefined
    function detach() {
      signal?.removeEventListener('abort', onAbort)
      if (timer !== undefined) {
        clearTimeout(timer)
        timer = undefined
      }
    }
    function onAbort() {
      waiters.delete(waiter)
      detach()
      // 排队期间的取消与传输层的取消是同一件事（`lib/cancellation.ts`）：上层只做一次判定。
      reject(requestCancelledError())
    }
    function onCeiling() {
      timer = undefined
      if (!waiters.delete(waiter)) return
      detach()
      reject(new Error(BACKEND_NOT_READY_MESSAGE))
    }
    const waiter: Waiter = { resolve, reject, detach }
    waiters.add(waiter)
    signal?.addEventListener('abort', onAbort, { once: true })
    timer = setTimeout(onCeiling, BACKEND_READY_WAIT_MS)
  })
}
