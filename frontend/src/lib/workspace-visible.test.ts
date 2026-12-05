import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * #493：`frontend.workspace_visible` 的「一次启动只记一次」判据。
 *
 * 事件本身的含义（工作区框架首帧已提交）由 `DesktopWorkspaceFrame` 的首次 commit
 * 决定，接线在 `DesktopWorkspaceFrame.workspace-visible.test.tsx` 与
 * `AppStartupGate.test.tsx` 里钉；这里只钉记录器自己的边界：只发一条、无载荷、
 * 重复调用不追加。
 */

const mocks = vi.hoisted(() => ({ recordWorkspaceVisible: vi.fn() }))

vi.mock('@/lib/desktop-api', () => ({
  recordWorkspaceVisible: mocks.recordWorkspaceVisible,
}))

type WorkspaceVisibleModule = typeof import('@/lib/workspace-visible')

/** 每个用例一份新模块实例：`recorded` 是「一个进程一次启动」的状态。 */
async function load(): Promise<WorkspaceVisibleModule> {
  vi.resetModules()
  return import('@/lib/workspace-visible')
}

beforeEach(() => {
  mocks.recordWorkspaceVisible.mockReset()
  mocks.recordWorkspaceVisible.mockResolvedValue(undefined)
})

describe('recordWorkspaceVisibleOnce', () => {
  it('records the static event exactly once', async () => {
    const { recordWorkspaceVisibleOnce } = await load()

    recordWorkspaceVisibleOnce()
    expect(mocks.recordWorkspaceVisible).toHaveBeenCalledTimes(1)
    // 无载荷：不传时间、不传路径、不传任何用户数据。
    expect(mocks.recordWorkspaceVisible).toHaveBeenCalledWith()

    recordWorkspaceVisibleOnce()
    recordWorkspaceVisibleOnce()
    expect(mocks.recordWorkspaceVisible).toHaveBeenCalledTimes(1)
  })

  it('starts recording again only after the per-start state is cleared', async () => {
    const { recordWorkspaceVisibleOnce, resetForTests } = await load()

    recordWorkspaceVisibleOnce()
    resetForTests()
    recordWorkspaceVisibleOnce()

    // 证明「只记一次」是记录器自己的判据，而不是碰巧只调用了一次。
    expect(mocks.recordWorkspaceVisible).toHaveBeenCalledTimes(2)
  })
})
