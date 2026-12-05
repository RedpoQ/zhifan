import { recordWorkspaceVisible } from '@/lib/desktop-api'

/**
 * `frontend.workspace_visible` 的记录点与「一次启动只记一次」判据（#493）。
 *
 * 事件的含义是**工作区框架的首帧已经提交**，不是「后端已经就绪」。记录点因此挂在
 * `DesktopWorkspaceFrame` 的首次 commit effect 上：框架挂上 DOM 的那一刻就记，
 * 与启动门的 `initializing` 阶段解耦。热启动（后端在首帧之前就已就绪）同样会经过
 * 一次框架首帧，所以同样有这条事件；反过来，它不保证早于 `backend.ready`——Rust 在
 * `setup` 里就能记下就绪，而渲染进程要等页面加载完才提交首帧。
 *
 * 三条约束：
 *
 * - **只读**：只发一条无载荷事件，不读后端状态、不等数据、不影响界面；
 * - **一次启动只记一次**：一个进程一次启动只有一个首帧，重复渲染、框架重新挂载
 *   （例如失败页重试后再进初始态）都不产生第二条；
 * - **失败静默**：`recordWorkspaceVisible` 自己吞掉 IPC 错误，浏览器构建直接跳过。
 */

let recorded = false

/** 记一次 `frontend.workspace_visible`；本次启动已记过则直接返回。 */
export function recordWorkspaceVisibleOnce(): void {
  if (recorded) return
  recorded = true
  void recordWorkspaceVisible()
}

/** 测试专用：清掉「本次启动已记录」的状态，避免它跨用例泄漏。 */
export function resetForTests(): void {
  recorded = false
}
