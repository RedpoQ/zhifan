/**
 * 工作区布局同步控件的展示契约（`docs/ARCHITECTURE_CONTRACT.md` §2.2「组件」行）。
 *
 * 三条锁死的行为：
 * 1. `unavailable` **不显示任何东西**（浏览器/后端未起、桌面端未连都是静默降级）；
 * 2. 冲突给出两个动作，名字说清结果，键盘可达；
 * 3. 保存失败是非模态提示 + 重试，不拦住继续编辑。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { WorkspaceSyncStatus } from './WorkspaceSyncStatus'
import type { WorkspacePersistenceStatus } from '@/lib/workspace/workspace-persistence'

function renderStatus(status: WorkspacePersistenceStatus, handlers: {
  onKeepLocal?: () => void
  onUseRemote?: () => void
  onRetry?: () => void
} = {}) {
  return render(<WorkspaceSyncStatus status={status} {...handlers} />)
}

describe('不打扰用户的状态', () => {
  it.each<WorkspacePersistenceStatus>([
    { status: 'unavailable', message: '无法连接本地服务，工作区布局暂未保存。' },
    { status: 'idle' },
    { status: 'loading' },
    { status: 'saving' },
    { status: 'saved', revision: 3, savedAt: '2026-11-15T10:00:00Z' },
  ])('$status 整块不渲染', (status) => {
    const { container } = renderStatus(status)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('冲突', () => {
  const conflict: WorkspacePersistenceStatus = {
    status: 'conflict',
    message: '服务端已有更新版本的布局，本地布局已保留。',
    remoteRevision: 4,
  }

  it('给出两个可读名称的动作，且都不是只靠颜色表意', () => {
    renderStatus(conflict)
    const control = screen.getByRole('group', { name: '工作区布局同步' })
    expect(control).toHaveTextContent('服务端已有更新版本的布局，本地布局已保留。')
    expect(screen.getByRole('button', { name: '保留本地布局' })).toBeVisible()
    expect(screen.getByRole('button', { name: '采用服务端布局' })).toBeVisible()
  })

  it('两个动作都能用键盘到达并触发', async () => {
    const onKeepLocal = vi.fn()
    const onUseRemote = vi.fn()
    renderStatus(conflict, { onKeepLocal, onUseRemote })
    const user = userEvent.setup()

    const keepLocal = screen.getByRole('button', { name: '保留本地布局' })
    const useRemote = screen.getByRole('button', { name: '采用服务端布局' })

    keepLocal.focus()
    expect(keepLocal).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(onKeepLocal).toHaveBeenCalledTimes(1)

    useRemote.focus()
    expect(useRemote).toHaveFocus()
    await user.keyboard(' ')
    expect(onUseRemote).toHaveBeenCalledTimes(1)
    // 两个动作是互斥选择：按一个不会顺带触发另一个。
    expect(onKeepLocal).toHaveBeenCalledTimes(1)
  })
})

describe('保存失败', () => {
  it('非模态：只有一句状态与一个重试动作', () => {
    const onRetry = vi.fn()
    renderStatus(
      { status: 'failed', message: '网络中断', retryable: true },
      { onRetry },
    )

    expect(screen.getByRole('status')).toHaveTextContent('网络中断')
    // 不是对话框：用户不必先处理它才能继续改布局。
    expect(screen.queryByRole('dialog')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重试保存' }))
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('不可重试的失败也留一个出口（按钮仍在，文案说明原因来自状态本身）', () => {
    renderStatus({ status: 'failed', message: '该快照版本不受支持。', retryable: false })
    expect(screen.getByRole('button', { name: '重试保存' })).toBeVisible()
  })
})
