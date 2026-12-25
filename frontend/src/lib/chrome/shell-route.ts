/**
 * 外壳当前渲染的是哪一族页面（工作台 / 设置），以及"回工作台"要去哪。
 *
 * 为什么需要这个模块：设置页不再挂载 `AgentDock`（S1 R2），而 **卸载不等于关闭**。
 * 面板的卸载清理要区分两种情况：
 *
 * 1. 用户关了面板（点关闭 / Esc / 拖到阈值以下）→ 既有契约 W-1：停止本地跟踪、
 *    丢弃在途 `createRun` 的结果（`AgentDock.tsx` 的 W-1 注释 + 对应测试）；
 * 2. 外层换成了设置布局，面板被**导航**卸载 → 运行中的 Agent 任务必须继续被跟踪，
 *    否则用户进一次设置就丢掉一次调用（用户明确要求"不得取消正在执行的任务"）。
 *
 * 组件卸载时拿不到"为什么被卸载"，所以由**唯一知道答案的地方**——`AppShell`
 * 渲染时——记下当前族。时机是对的而不是凑巧：React 先完成新树的 render，再进入
 * commit 的删除阶段（旧子树的 layout effect / 卸载清理），因此面板的清理一定读到
 * 本帧的族。
 *
 * 保守默认：未经 `noteShellRouteFamily` 显式记录的读者一律得到 `'workspace'`，
 * 也就是 W-1 的旧行为（停止跟踪）。这样"忘了记"最多退化回旧语义，不会变成
 * 谁都没在跟踪的野轮询。
 */

export type ShellRouteFamily = 'workspace' | 'settings'

let family: ShellRouteFamily = 'workspace'
let lastWorkspacePath: string = '/'

/** 由 `AppShell` 在渲染期调用（同一帧内幂等，重复调用无副作用）。 */
export function noteShellRouteFamily(next: ShellRouteFamily, pathname: string): void {
  family = next
  // 记住最后一个**非设置**路径：「返回工作台」要回到用户真正离开的地方，
  // 而不是硬编码的首页。`/settings` 自己不覆盖这个记忆。
  if (next !== 'settings' && pathname.startsWith('/') && !pathname.startsWith('/settings')) {
    lastWorkspacePath = pathname
  }
}

export function currentShellRouteFamily(): ShellRouteFamily {
  return family
}

/** 「返回工作台」的目标：本会话最后停留的工作台路径（默认概览）。 */
export function lastWorkspaceLocation(): string {
  return lastWorkspacePath
}

/** 测试用：回到冷启动状态。 */
export function resetShellRouteFamily(): void {
  family = 'workspace'
  lastWorkspacePath = '/'
}
