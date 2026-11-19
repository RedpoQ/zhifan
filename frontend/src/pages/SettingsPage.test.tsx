import { fireEvent, render, screen, within } from '@testing-library/react'
import { useRef } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import * as api from '@/lib/api'
import * as notesClient from '@/lib/clients/notes'
import {
  CHROME_LAYOUT_STORAGE_KEY,
  DEFAULT_CHROME_LAYOUT,
  getChromeLayout,
  resetChromeLayout,
  setAgentOpen,
  setAgentWidth,
  setSidebarCollapsed,
  setSidebarWidth,
} from '@/lib/chrome/layout-preferences'
import { getCurrentDocumentFromStorage, saveCurrentDocumentId } from '@/lib/document-session'
import { SettingsLayout } from '@/components/settings/layout/SettingsLayout'
import { SettingsPage } from './SettingsPage'

vi.mock('@/lib/desktop-api', () => ({
  getBackendStatus: vi.fn(),
  getDiagnosticLogInfo: vi.fn(),
  clearDiagnosticLogs: vi.fn(),
}))
// 内容数据的 client 只用来证明“恢复默认布局”不会顺手发请求。
vi.mock('@/lib/api', () => ({
  getDocuments: vi.fn(),
  // Agent Provider 区块是自包含的：设置页用例只需要它拿到空列表与「没有运行时」，
  // 它的业务行为由 `components/settings/agent-provider/*.test.tsx` 覆盖。
  listAgentProviders: vi.fn(async () => ({ providers: [] })),
  getAgentCapability: vi.fn(async () => ({
    runtime_ready: false,
    profile_ready: false,
    credential_configured: false,
    reason: 'no_runtime',
  })),
  getAgentUsageDaily: vi.fn(async () => emptyUsageReport('day')),
  getAgentUsageByModel: vi.fn(async () => emptyUsageReport('model')),
}))

function emptyUsageReport(groupBy: 'day' | 'model') {
  return {
    groupBy,
    from: '2026-11-07T00:00:00+00:00',
    to: '2026-11-14T00:00:00+00:00',
    buckets: [],
    totals: {
      calls: 0,
      measuredCalls: 0,
      unknownCalls: 0,
      partialCalls: 0,
      partial: false,
      usageSource: 'unknown' as const,
      promptTokens: null,
      completionTokens: null,
      totalTokens: null,
      pricedCalls: 0,
      unpricedCalls: 0,
      cost: null,
      costCurrency: null,
      priceVersion: null,
      costSource: null,
    },
  }
}
vi.mock('@/lib/clients/notes', () => ({
  listNotes: vi.fn(),
  createNote: vi.fn(),
  searchNotes: vi.fn(),
}))
vi.mock('@/lib/version', () => ({ APP_DISPLAY_VERSION: 'v-test' }))

const getBackendStatus = vi.mocked(desktopApi.getBackendStatus)
const getDiagnosticLogInfo = vi.mocked(desktopApi.getDiagnosticLogInfo)
const clearDiagnosticLogs = vi.mocked(desktopApi.clearDiagnosticLogs)

/**
 * 设置页现在挂在 `SettingsLayout` 里（左分类导航 + 内容区都由布局拥有），
 * 所以用例要在真实布局里渲染：分类导航、正文限宽、单一 `main` 都是布局的职责。
 */
function LayoutHarness() {
  const mainRef = useRef<HTMLElement>(null)
  return <SettingsLayout mainRef={mainRef} />
}

function renderPage(initialEntries: string[] = ['/settings']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <Routes>
        <Route element={<LayoutHarness />}>
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

/** 分类导航里的一项（S1 起是链接 + `aria-current`，不再是 `button` + `aria-pressed`）。 */
function tab(label: string): HTMLElement {
  return within(screen.getByRole('navigation', { name: '设置分类' })).getByRole('link', { name: label })
}

// hash 深链读取 `window.location.hash`：用例之间必须回到空 hash，避免互相污染。
const originalHash = window.location.hash

/** 「当前能力」那块：`#settings-about` 里的第二张 article（跨两列的那一块）。 */
function capabilitiesCard(): Element | null {
  return document.querySelectorAll('#settings-about article')[1] ?? null
}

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

const diagnosticLogInfo: desktopApi.DiagnosticLogInfo = {
  directory: '/home/tester/.local/share/com.zhifan.desktop/logs',
  file_name: 'zhifan-desktop.log',
  max_file_bytes: 512 * 1024,
  max_rotated_files: 3,
  max_total_bytes: 2 * 1024 * 1024,
  files: [
    { name: 'zhifan-desktop.log', bytes: 2048 },
    { name: 'zhifan-desktop.log.1', bytes: 1024 },
  ],
  total_bytes: 3072,
}

beforeEach(() => {
  vi.clearAllMocks()
  getBackendStatus.mockResolvedValue(runningStatus)
  getDiagnosticLogInfo.mockResolvedValue(diagnosticLogInfo)
  clearDiagnosticLogs.mockResolvedValue(2)
  // 外壳布局偏好是模块级状态：每个用例先回到默认，避免跨用例污染。
  resetChromeLayout()
  window.localStorage.clear()
  vi.mocked(api.getDocuments).mockClear()
  vi.mocked(notesClient.listNotes).mockClear()
  vi.mocked(notesClient.createNote).mockClear()
})

afterEach(() => {
  window.history.replaceState(null, '', `${window.location.pathname}${originalHash}`)
})

describe('SettingsPage', () => {
  it('labels the five stable sections and keeps the real app version behind 关于', () => {
    renderPage()

    for (const label of ['通用', 'AI 与模型', '数据与备份', '运行与诊断', '关于']) {
      expect(tab(label)).toBeInTheDocument()
    }
    // 旧的桌面伪配置卡（/api/desktop/* 的 DeepSeek/MiMo 二选一）不再挂在模型标签里。
    expect(screen.queryByTestId('ai-settings')).not.toBeInTheDocument()

    fireEvent.click(tab('关于'))
    expect(screen.getByRole('heading', { name: 'v-test 桌面版' })).toBeInTheDocument()
  })

  it('mounts only the active section and reloads provider data on re-entry', async () => {
    renderPage()

    expect(tab('通用')).toHaveAttribute('aria-current', 'page')
    expect(document.getElementById('settings-appearance')).toBeInTheDocument()
    expect(document.getElementById('settings-learning')).toBeNull()
    expect(api.listAgentProviders).not.toHaveBeenCalled()
    expect(getBackendStatus).not.toHaveBeenCalled()

    fireEvent.click(tab('AI 与模型'))
    expect(tab('AI 与模型')).toHaveAttribute('aria-current', 'page')
    expect(document.getElementById('settings-appearance')).toBeNull()
    await screen.findByRole('heading', { name: 'DeepSeek' })
    expect(api.listAgentProviders).toHaveBeenCalledTimes(1)

    fireEvent.click(tab('通用'))
    expect(screen.queryByTestId('agent-provider-settings')).not.toBeInTheDocument()
    fireEvent.click(tab('AI 与模型'))
    await screen.findByRole('heading', { name: 'DeepSeek' })
    expect(api.listAgentProviders).toHaveBeenCalledTimes(2)
    expect(document.querySelectorAll('section[id^="settings-"]')).toHaveLength(1)
    expect(document.querySelectorAll('section[id^="settings-"][hidden]')).toHaveLength(0)
  })

  it.each(['settings-appearance', 'settings-data', 'settings-about'])(
    '%s does not read inactive provider, usage or diagnostics data', (section) => {
      renderPage([`/settings?tab=${section}`])
      expect(api.listAgentProviders).not.toHaveBeenCalled()
      expect(api.getAgentCapability).not.toHaveBeenCalled()
      expect(api.getAgentUsageDaily).not.toHaveBeenCalled()
      expect(api.getAgentUsageByModel).not.toHaveBeenCalled()
      expect(getBackendStatus).not.toHaveBeenCalled()
      expect(document.querySelectorAll('section[id^="settings-"]')).toHaveLength(1)
    },
  )

  it('opens the section named by ?tab=', async () => {
    renderPage(['/settings?tab=settings-learning'])
    expect(tab('AI 与模型')).toHaveAttribute('aria-current', 'page')
    await screen.findByTestId('agent-provider-settings')
  })

  // ego 实测 1280px 宽下 5 个标签折成「3+2」两行。标签是固定集合，不按空间换行：
  // 保持单行，空间不足时横向滚动（复用顶栏标签条的既有机制：不 wrap + overflow-x-auto）。
  it('keeps the five section labels on one scrollable line', () => {
    renderPage()

    const nav = screen.getByRole('navigation', { name: '设置分类' })
    expect(nav.className).toContain('overflow-x-auto')
    expect(nav.className).not.toContain('flex-wrap')

    const labels = within(nav).getAllByRole('link')
    expect(labels.map((link) => link.textContent)).toEqual([
      '通用',
      'AI 与模型',
      '数据与备份',
      '运行与诊断',
      '关于',
    ])
    // 每个标签自己不折行、不被压缩，滚动才有意义。
    for (const label of labels) {
      expect(label.className).toContain('shrink-0')
      expect(label.className).toContain('whitespace-nowrap')
    }
  })

  it('opens the section named by the legacy #id deep link', () => {
    // Agent 面板的「去设置」用锚点深链：`/settings#settings-learning`。
    window.history.replaceState(null, '', '/settings#settings-learning')
    renderPage()
    expect(tab('AI 与模型')).toHaveAttribute('aria-current', 'page')
  })

  it('keeps about in one column and limits the content independently of the viewport', () => {
    renderPage(['/settings?tab=settings-about'])
    const about = document.getElementById('settings-about')!
    expect(about.className).not.toMatch(/grid-cols-3/)
    const capabilities = capabilitiesCard()!
    expect(capabilities.className).not.toMatch(/col-span/)
    expect(about.closest('main > div')).toHaveClass('max-w-[880px]')
  })

  it('lists the implemented input formats and does not claim PDF-only parsing', () => {
    renderPage(['/settings?tab=settings-about'])

    // 能力清单的每一项都必须写出来，这是「已实现范围」的文案要求本身。
    expect(document.getElementById('settings-about')).toHaveTextContent(
      '单篇资料 PDF / DOCX / Markdown / PPTX 文本提取',
    )
    expect(screen.queryByText('单个文本型 PDF 上传与解析')).not.toBeInTheDocument()
    expect(screen.queryByText(/OCR/)).not.toBeInTheDocument()
  })

  it('shows the read-only local service diagnostics from getBackendStatus', async () => {
    renderPage(['/settings?tab=settings-service'])

    const diagnostics = document.querySelector('details')
    expect(diagnostics).not.toBeNull()
    expect(within(diagnostics as HTMLElement).getByText('本地服务状态与日志')).toBeInTheDocument()
    expect(within(diagnostics as HTMLElement).getByText('最近日志')).toBeInTheDocument()
    expect(await within(diagnostics as HTMLElement).findByText('状态：运行中')).toBeInTheDocument()
    expect(within(diagnostics as HTMLElement).getByText('[auto-start] backend ready')).toBeInTheDocument()
    // 内存日志与磁盘诊断日志的差别必须写在界面上：一个不上传但可能带本机路径，
    // 另一个有界轮转、只记固定事件代码。
    expect(diagnostics).toHaveTextContent(/内存里的最近 200 行运行日志/)
    expect(diagnostics).toHaveTextContent(/可能带本机路径/)
    // Process lifecycle is owned by Rust; settings must not offer process controls.
    expect(screen.queryByRole('button', { name: /停止本地服务|重启本地服务/ })).not.toBeInTheDocument()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)
  })

  it('shows the bounded diagnostic log directory and can clear it', async () => {
    renderPage(['/settings?tab=settings-service'])

    const diagnostics = document.querySelector('details') as HTMLElement
    const directory = await within(diagnostics).findByText(
      '/home/tester/.local/share/com.zhifan.desktop/logs',
    )
    expect(directory).toBeInTheDocument()
    expect(diagnostics).toHaveTextContent(/当前保留 2 个文件，共 3\.0 KB/)
    expect(diagnostics).toHaveTextContent(/只记录固定事件代码与计数\/布尔字段/)
    expect(diagnostics).not.toHaveTextContent(/desktop-startup\.log/)

    fireEvent.click(within(diagnostics).getByRole('button', { name: '清除诊断日志' }))

    expect(await within(diagnostics).findByText('已清除 2 个日志文件')).toBeInTheDocument()
    expect(clearDiagnosticLogs).toHaveBeenCalledTimes(1)
    // 清除后重新读一次目录事实，而不是本地猜一个文件列表。
    expect(getDiagnosticLogInfo).toHaveBeenCalledTimes(2)
  })

  it('shows clear browser-mode status and hints when desktop log directory is absent', async () => {
    getBackendStatus.mockResolvedValue({
      ...runningStatus,
      running: false,
      healthy: false,
      has_child: false,
      controlled_by_desktop: false,
      status: 'stopped',
      message: '后端未运行',
      recent_logs: [],
      last_health_error: '无法连接到 http://127.0.0.1:8010/health',
    })
    getDiagnosticLogInfo.mockResolvedValue(null)
    renderPage(['/settings?tab=settings-service'])

    const diagnostics = document.querySelector('details') as HTMLElement
    expect(await within(diagnostics).findByText('运行模式：浏览器调试（http://127.0.0.1:8010）')).toBeInTheDocument()
    expect(await within(diagnostics).findByText('当前为浏览器调试模式，无桌面端本地日志目录')).toBeInTheDocument()
    expect(diagnostics).toHaveTextContent(/当前未检测到本地后端（127\.0\.0\.1:8010）/)
    expect(within(diagnostics).getByRole('button', { name: '清除诊断日志' })).toBeDisabled()
  })
})

// ---------------------------------------------------------------------------
// F12：设置页的信息层级——标题不套卡、不叠双框、分区风格一致、锚点不被顶部戴住。
// ---------------------------------------------------------------------------

describe('SettingsPage 信息层级', () => {
  it('把页面标题留在卡片之外，卡片只装分区内容', () => {
    renderPage()

    const heading = screen.getByRole('heading', { level: 1, name: '知返设置' })
    // 卡片的两道标志：白底 `bg-card` 与抬起阴影 `shadow-card`。
    expect(heading.closest('.shadow-card')).toBeNull()
    expect(heading.closest('.bg-card')).toBeNull()
  })

  it('每张分区卡内部不再套第二层边框', () => {
    renderPage(['/settings?tab=settings-about'])

    const capabilities = capabilitiesCard()
    expect(capabilities).not.toBeNull()
    // 四个能力项排在分区卡里，靠间距分层，不再各自是一个 `SURFACE_BLOCK`。
    expect(capabilities!.querySelectorAll('.rounded-card')).toHaveLength(0)
    // 整页只有一层分区卡背影：卡片数量等于分区数量，没有卡中卡。
    expect(document.querySelectorAll('.shadow-card .shadow-card')).toHaveLength(0)
  })

  it('“服务与诊断”是普通分区，不再为一行折叠摘要占一整张卡', () => {
    renderPage(['/settings?tab=settings-service'])

    const service = document.getElementById('settings-service')
    expect(service).not.toBeNull()
    expect(service!.className).toContain('scroll-mt-24')
    expect(service!.querySelector('.shadow-card')).toBeNull()
  })

  it('五个锚点分区都带滚动上边距', () => {
    renderPage()

    for (const id of [
      'settings-appearance',
      'settings-learning',
      'settings-data',
      'settings-service',
      'settings-about',
    ]) {
      const main = document.getElementById('main-content')!
      if (id !== 'settings-appearance') main.scrollTop = 300
      fireEvent.click(within(screen.getByRole('navigation', { name: '设置分类' })).getByRole('link', {
        name: { 'settings-appearance': '通用', 'settings-learning': 'AI 与模型', 'settings-data': '数据与备份', 'settings-service': '运行与诊断', 'settings-about': '关于' }[id],
      }))
      const section = document.getElementById(id)
      expect(section, id).not.toBeNull()
      expect(section!.className, id).toContain('scroll-mt-24')
      expect(main.scrollTop).toBe(0)
    }
  })
})

// ---------------------------------------------------------------------------
// F10：`resetChromeLayout()` 之前是死代码，现在只能从设置页调用。
// ---------------------------------------------------------------------------

describe('SettingsPage 恢复默认布局', () => {
  it('把侧栏/Agent 的比例、折叠与开合一起恢复默认，且不碰内容状态', async () => {
    setSidebarWidth(360)
    setSidebarCollapsed(true)
    setAgentWidth(480)
    setAgentOpen(true)
    saveCurrentDocumentId('doc_keep')
    expect(getChromeLayout()).not.toEqual(DEFAULT_CHROME_LAYOUT)

    renderPage()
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
    renderPage()

    expect(screen.queryByTestId('layout-reset-notice')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '恢复默认布局' }))

    expect(screen.getByTestId('layout-reset-notice')).toBeInTheDocument()
    expect(getChromeLayout()).toEqual(DEFAULT_CHROME_LAYOUT)
  })
})
