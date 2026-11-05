/**
 * ViewAdapter：一种内容的加载 / 上下文 / 序列化 / 释放接口。
 *
 * 形状由 W0 冻结的 `docs/architecture/DESKTOP_V1_CONTRACTS.md` §1.6 规定。
 * 实现者（W3、W4、W6）负责内容本身；宿主（`components/workspace-host`）负责
 * 生命周期：**tab 关闭或换内容时必须确定性调用 `release()`**。
 *
 * 硬约束：
 * - `lib/workspace/**` 不 import `pages`/`components`；React 注册表在
 *   `components/workspace-host/registry.ts`，这里只有纯接口；
 * - `load()` 可能因用户快速切换而被丢弃，实现必须容忍“释放后 resolve”；
 * - `serializeState()` 的返回值必须能 JSON 序列化（会进入工作区快照）。
 */

import type { ContentRef } from './content-ref'
import type { ViewTarget } from './context-envelope'

/** 视图身份：同一资源在两个 pane 打开时是两个 view。 */
export interface ViewAdapterInit {
  paneId: string
  tabId: string
}

export interface ViewAdapter {
  /** 渲染器标识，用于诊断与测试；不代表 React 组件本身。 */
  readonly rendererKey: string
  load(ref: ContentRef): Promise<void>
  /**
   * 当前可引用上下文。宿主据此构造 `ContextEnvelope.target`：
   * pane/tab 身份来自 `ViewAdapterInit`，`resource` 与 `expectedRevision` 来自实现。
   */
  readContext(): ViewTarget | null
  serializeState(): unknown
  restoreState(state: unknown): void
  isDirty(): boolean
  release(): void
}
