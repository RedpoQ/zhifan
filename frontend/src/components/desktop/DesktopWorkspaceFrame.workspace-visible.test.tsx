import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DesktopWorkspaceFrame } from './DesktopWorkspaceFrame'
import { resetForTests } from '@/lib/workspace-visible'

/**
 * #493：`frontend.workspace_visible` 的记录点是**工作区框架的首帧**。
 *
 * 两件事必须由这个文件钉住，因为它们是 #493 的核心口径：
 *
 * 1. 记录点是框架自己，不是启动门的 `initializing` 阶段——所以这里单独挂载框架，
 *    不经过任何启动门、不读后端状态，事件也必须已经发出；
 * 2. 一个进程一次启动只记一次：重复渲染、框架重新挂载都不产生第二条。
 *
 * 热启动（后端在首帧前就已就绪）时的顺序由
 * `AppStartupGate.test.tsx`「records the frame-visible event before the readiness
 * read lands」钉住。
 */

vi.mock('@/lib/desktop-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-api')>()
  return { ...actual, recordWorkspaceVisible: vi.fn() }
})

vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

async function recordWorkspaceVisibleStub() {
  const desktopApi = await import('@/lib/desktop-api')
  return vi.mocked(desktopApi.recordWorkspaceVisible)
}

function renderFrame() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <DesktopWorkspaceFrame>
        <div data-testid="frame-content">正在准备本地学习空间…</div>
      </DesktopWorkspaceFrame>
    </MemoryRouter>,
  )
}

beforeEach(async () => {
  resetForTests()
  const recordWorkspaceVisible = await recordWorkspaceVisibleStub()
  recordWorkspaceVisible.mockReset()
  recordWorkspaceVisible.mockResolvedValue(undefined)
})

describe('DesktopWorkspaceFrame workspace-visible event', () => {
  it('records frontend.workspace_visible on the frame first commit, with no gate and no backend read', async () => {
    const recordWorkspaceVisible = await recordWorkspaceVisibleStub()

    renderFrame()

    // 事件在首帧提交的同一个动作里就发出，不等任何后端事实。
    expect(screen.getByTestId('desktop-workspace-frame')).toBeInTheDocument()
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)
    // 无载荷：不传时间、不传启动阶段、不传任何用户数据。
    expect(recordWorkspaceVisible).toHaveBeenCalledWith()
  })

  it('does not record a second event for repeated renders or a remount within one start', async () => {
    const recordWorkspaceVisible = await recordWorkspaceVisibleStub()

    const { rerender, unmount } = renderFrame()
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)

    rerender(
      <MemoryRouter initialEntries={['/']}>
        <DesktopWorkspaceFrame>
          <div data-testid="frame-content">正在准备本地学习空间…</div>
        </DesktopWorkspaceFrame>
      </MemoryRouter>,
    )
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)

    // 失败页重试后重新进入初始态会让框架重新挂载：仍属于同一次启动，不记第二条。
    unmount()
    renderFrame()
    expect(recordWorkspaceVisible).toHaveBeenCalledTimes(1)
  })
})
