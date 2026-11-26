import { render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ThreadOpenUICard } from './ThreadOpenUICard'

const adapterSpy = vi.hoisted(() => ({ load: vi.fn(async () => {}), release: vi.fn() }))

vi.mock('@/components/layout/workspace-registry', () => ({
  onSubmit: vi.fn(),
  resolveArtifact: vi.fn(),
}))

vi.mock('@/components/workspace-host/openui', () => ({
  createOpenUIAdapter: () => adapterSpy,
  OpenUIView: () => <div data-testid="openui-view" />,
}))

// #130：卸载时必须走 ViewAdapter 的 release()，旧代码调用不存在的 dispose?.() 导致适配器泄漏。
describe('ThreadOpenUICard 生命周期', () => {
  it('挂载时加载 artifact，卸载时调用 adapter.release()', () => {
    const { unmount } = render(<ThreadOpenUICard artifactId="art_1" />)
    expect(adapterSpy.load).toHaveBeenCalledWith({ kind: 'openui', id: 'art_1' })
    expect(adapterSpy.release).not.toHaveBeenCalled()

    unmount()
    expect(adapterSpy.release).toHaveBeenCalledTimes(1)
  })
})
