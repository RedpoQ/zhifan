import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import * as api from '@/lib/api'
import * as notesClient from '@/lib/clients/notes'
import {
  CHROME_LAYOUT_STORAGE_KEY,
  DEFAULT_CHROME_LAYOUT,
  getChromeLayout,
  resetChromeLayout,
  setAgentOpen,
  setAgentRatio,
  setSidebarCollapsed,
  setSidebarRatio,
} from '@/lib/chrome/layout-preferences'
import { getCurrentDocumentFromStorage, saveCurrentDocumentId } from '@/lib/document-session'
import { SettingsPage } from './SettingsPage'

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: vi.fn(),
}))
// 内容数据的 client 只用来证明“恢复默认布局”不会顺手发请求。
vi.mock('@/lib/api', () => ({ getDocuments: vi.fn() }))
vi.mock('@/lib/clients/notes', () => ({
  listNotes: vi.fn(),
  createNote: vi.fn(),
  searchNotes: vi.fn(),
}))
vi.mock('@/components/settings/DesktopSettingsCard', () => ({
  DesktopSettingsCard: () => <div data-testid="ai-settings">AI 配置</div>,
}))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)

const runningStatus: desktopApi.BackendStatus = {
  running: true,
  healthy: true,
  has_child: true,
  controlled_by_desktop: true,
  port: 8010,
  port_in_use: true,
  status: 'running',
  message: 'Desktop 本地后端通过 IPC 运行',
  recent_logs: ['[auto-start] backend ready'],
  last_error: null,
  last_health_error: null,
  last_exit_code: null,
  command: 'python -m uvicorn',
  cwd: '/app/backend',
}

beforeEach(() => {
  getBackendStatus.mockResolvedValue(runningStatus)
  // 外壳布局偏好是模块级状态：每个用例先回到默认，避免跨用例污染。
  resetChromeLayout()
  window.localStorage.clear()
  vi.mocked(api.getDocuments).mockClear()
  vi.mocked(notesClient.listNotes).mockClear()
  vi.mocked(notesClient.createNote).mockClear()
})

describe('SettingsPage', () => {
  it('keeps the AI settings card and the real app version', () => {
    render(<SettingsPage />)

    expect(screen.getByTestId('ai-settings')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'v-test 桌面版' })).toBeInTheDocument()
  })

  it('enables three columns only where every column still clears 360px', () => {
    render(<SettingsPage />)

    const about = document.getElementById('settings-about') as HTMLElement | null
    expect(about).not.toBeNull()
    // 1200px 默认窗口下中央列约 1000px：三列每列只有~323px，不能启用。
    // 从 2xl(1536) 起中央列内容宽约 1280px，每列才 ≥360px。
    expect(about).toHaveClass('2xl:grid-cols-3')
    expect(about!.className).not.toMatch(/(^|\s)lg:grid-cols-3(\s|$)/)
    // 跨列也必须跟三列同断点：1 列时 `lg:col-span-2` 会造出一条隐式列，“当前能力”
    // 那块会比上面那块窄一半（真实浏览器 1200px 下测得 [662, 1001]）。
    const capabilities = screen.getByText('当前能力').closest('article')
    expect(capabilities).toHaveClass('2xl:col-span-2')
    expect(capabilities!.className).not.toMatch(/(^|\s)lg:col-span-2(\s|$)/)
  })

  it('lists the implemented input formats and does not claim PDF-only parsing', () => {
    render(<SettingsPage />)

    expect(screen.getByText('单篇资料 PDF / DOCX / Markdown / PPTX 文本提取')).toBeInTheDocument()
    expect(screen.queryByText('单个文本型 PDF 上传与解析')).not.toBeInTheDocument()
    expect(screen.queryByText(/OCR/)).not.toBeInTheDocument()
  })

  it('shows the read-only local service diagnostics from getBackendStatus', async () => {
    render(<SettingsPage />)

    expect(screen.getByText('本地服务状态与日志')).toBeInTheDocument()
    expect(screen.getByText('最近日志')).toBeInTheDocument()
    expect(await screen.findByText('状态：运行中')).toBeInTheDocument()
    expect(screen.getByText('[auto-start] backend ready')).toBeInTheDocument()
    expect(screen.getByText(/desktop-startup\.log/)).toBeInTheDocument()
    // Process lifecycle is owned by Rust; settings must not offer process controls.
    expect(screen.queryByRole('button', { name: /停止本地服务|重启本地服务/ })).not.toBeInTheDocument()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)
  })
})

// ---------------------------------------------------------------------------
// F12：设置页的信息层级——标题不套卡、不叠双框、分区风格一致、锚点不被顶部戴住。
// ---------------------------------------------------------------------------

describe('SettingsPage 信息层级', () => {
  it('把页面标题留在卡片之外，卡片只装分区内容', () => {
    render(<SettingsPage />)

    const heading = screen.getByRole('heading', { level: 1, name: '知返设置' })
    // 卡片的两道标志：白底 `bg-card` 与抬起阴影 `shadow-card`。
    expect(heading.closest('.shadow-card')).toBeNull()
    expect(heading.closest('.bg-card')).toBeNull()
  })

  it('每张分区卡内部不再套第二层边框', () => {
    render(<SettingsPage />)

    const capabilities = screen.getByText('当前能力').closest('article')
    expect(capabilities).not.toBeNull()
    // 四个能力项排在分区卡里，靠间距分层，不再各自是一个 `SURFACE_BLOCK`。
    expect(capabilities!.querySelectorAll('.rounded-card')).toHaveLength(0)
    // 整页只有一层分区卡背影：卡片数量等于分区数量，没有卡中卡。
    expect(document.querySelectorAll('.shadow-card .shadow-card')).toHaveLength(0)
  })

  it('“服务与诊断”是普通分区，不再为一行折叠摘要占一整张卡', () => {
    render(<SettingsPage />)

    const service = document.getElementById('settings-service')
    expect(service).not.toBeNull()
    expect(service!.className).toContain('scroll-mt-24')
    expect(service!.querySelector('.shadow-card')).toBeNull()
  })

  it('五个锚点分区都带滚动上边距', () => {
    render(<SettingsPage />)

    for (const id of [
      'settings-appearance',
      'settings-learning',
      'settings-data',
      'settings-service',
      'settings-about',
    ]) {
      const section = document.getElementById(id)
      expect(section, id).not.toBeNull()
      expect(section!.className, id).toContain('scroll-mt-24')
    }
  })
})

// ---------------------------------------------------------------------------
// F10：`resetChromeLayout()` 之前是死代码，现在只能从设置页调用。
// ---------------------------------------------------------------------------

describe('SettingsPage 恢复默认布局', () => {
  it('把侧栏/Agent 的比例、折叠与开合一起恢复默认，且不碰内容状态', async () => {
    setSidebarRatio(0.35)
    setSidebarCollapsed(true)
    setAgentRatio(0.45)
    setAgentOpen(true)
    saveCurrentDocumentId('doc_keep')
    expect(getChromeLayout()).not.toEqual(DEFAULT_CHROME_LAYOUT)

    render(<SettingsPage />)
    fireEvent.click(screen.getByRole('button', { name: '恢复默认布局' }))

    expect(getChromeLayout()).toEqual(DEFAULT_CHROME_LAYOUT)
    expect(window.localStorage.getItem(CHROME_LAYOUT_STORAGE_KEY)).toBeNull()
    // 内容状态不属于外壳布局：当前资料指针原样保留。
    expect(getCurrentDocumentFromStorage()?.id).toBe('doc_keep')

    const notice = await screen.findByTestId('layout-reset-notice')
    expect(notice).toHaveTextContent('已恢复默认布局')
    expect(notice).toHaveTextContent('不受影响')
    expect(notice.textContent).not.toMatch(/清空|删除/)

    // 重置不发任何资料/笔记请求。
    expect(api.getDocuments).not.toHaveBeenCalled()
    expect(notesClient.listNotes).not.toHaveBeenCalled()
    expect(notesClient.createNote).not.toHaveBeenCalled()
  })

  it('即使当前已是默认布局，也给出一句可感知的结果', () => {
    render(<SettingsPage />)

    expect(screen.queryByTestId('layout-reset-notice')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '恢复默认布局' }))

    expect(screen.getByTestId('layout-reset-notice')).toBeInTheDocument()
    expect(getChromeLayout()).toEqual(DEFAULT_CHROME_LAYOUT)
  })
})
