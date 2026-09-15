import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'

let DesktopPage: typeof import('./DesktopPage').DesktopPage

vi.mock('@/lib/desktop-api', () => ({
  getConfigStatus: vi.fn(),
}))

vi.mock('@/components/desktop/LauncherPanel', () => ({
  LauncherPanel: ({ onOpenSettings }: { onOpenSettings: () => void }) => (
    <div>
      <div data-testid="launcher">launcher</div>
      <button type="button" onClick={onOpenSettings}>
        配置 AI（可选）
      </button>
    </div>
  ),
}))

vi.mock('@/components/settings/DesktopSettingsCard', () => ({
  DesktopSettingsCard: () => <div data-testid="settings">settings</div>,
}))

const getConfigStatus = vi.mocked(desktopApi.getConfigStatus)

beforeAll(async () => {
  Object.assign(globalThis, {
    __ZHIFAN_VERSION__: 'test',
    __ZHIFAN_CHANNEL__: 'test',
    __ZHIFAN_DISPLAY_VERSION__: 'test',
  })
  ;({ DesktopPage } = await import('./DesktopPage'))
})

beforeEach(() => {
  vi.clearAllMocks()
})

describe('DesktopPage first-run shell', () => {
  it('shows the launcher immediately and leaves settings reachable without reading config first', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <DesktopPage />
      </MemoryRouter>,
    )

    expect(screen.getByTestId('launcher')).toBeInTheDocument()
    expect(getConfigStatus).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'AI 配置' }))
    expect(screen.getByTestId('settings')).toBeInTheDocument()
  })
})
