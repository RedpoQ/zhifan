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
import { ReadingBlocks } from '@/components/reading'
import { setReadingFontSize } from '@/lib/chrome/reading-preferences'
import { SettingsLayout } from '@/components/settings/layout/SettingsLayout'
import { SettingsPage } from './SettingsPage'

const desktopMock = vi.hoisted(() => ({
  isTauri: true,
}))

vi.mock('@/lib/desktop-api', () => ({
  isDesktopMode: () => desktopMock.isTauri,
  getBackendStatus: vi.fn(),
  getDiagnosticLogInfo: vi.fn(),
  clearDiagnosticLogs: vi.fn(),
}))

const transportMock = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  API_BASE_URL: 'http://127.0.0.1:18015',
  getTransport: () => transportMock,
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
  desktopMock.isTauri = true
  getBackendStatus.mockResolvedValue(runningStatus)
  getDiagnosticLogInfo.mockResolvedValue(diagnosticLogInfo)
  clearDiagnosticLogs.mockResolvedValue(2)
  transportMock.send.mockResolvedValue({
    status: 200,
    contentType: 'application/json',
    text: '{"status":"ok"}',
  })
  // 外壳布局偏好是模块级状态：每个用例先回到默认，避免跨用例污染。
  resetChromeLayout()
  window.localStorage.clear()
  vi.mocked(api.getDocuments).mockClear()
  vi.mocked(notesClient.listNotes).mockClear()
  vi.mocked(notesClient.createNote).mockClear()
})

afterEach(() => {
  window.history.replaceState(null, '', `${window.location.pathname}${originalHash}`)
  vi.restoreAllMocks()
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
    '%s does not read inactive provider, usage or diagnostics data',
    (section) => {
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
    for (const label of labels) {
      expect(label.className).toContain('shrink-0')
      expect(label.className).toContain('whitespace-nowrap')
    }
  })

  it('opens the section named by the legacy #id deep link', () => {
    window.history.replaceState(null, '', '/settings#settings-learning')
    renderPage()
    expect(tab('AI 与模型')).toHaveAttribute('aria-current', 'page')
  })

  it('keeps about in one column and limits the content independently of the viewport', () => {
    renderPage(['/settings?tab=settings-about'])
    const about = document.getElementById('settings-about')!
    expect(about.className).not.toMatch(/grid-cols-3/)
    expect(about.closest('main > div')).toHaveClass('max-w-[880px]')
  })

  it('removes engineering jargon on appearance/about and keeps local-first copy concise', () => {
    vi.spyOn(window.navigator, 'platform', 'get').mockReturnValue('Linux x86_64')
    renderPage(['/settings?tab=settings-appearance'])

    const appearance = document.getElementById('settings-appearance')!
    expect(appearance).not.toHaveTextContent('220px')
    expect(appearance).toHaveTextContent('Ctrl+K')
    expect(appearance).not.toHaveTextContent('⌘K')

    fireEvent.click(tab('关于'))
    const about = document.getElementById('settings-about')!
    expect(about).toHaveTextContent('知返是本地优先的主动学习工作台')
    expect(screen.queryByText('当前核心能力')).not.toBeInTheDocument()
    expect(about).not.toHaveTextContent(/OpenUI|SQLite|长期容器|运行时装配/)
  })

  it('shows ⌘K shortcut hint on Apple platforms', () => {
    vi.spyOn(window.navigator, 'platform', 'get').mockReturnValue('MacIntel')
    renderPage(['/settings?tab=settings-appearance'])
    expect(document.getElementById('settings-appearance')).toHaveTextContent('⌘K')
  })

  it('shows the read-only local service diagnostics from getBackendStatus in desktop mode', async () => {
    renderPage(['/settings?tab=settings-service'])

    const card = screen.getByTestId('local-service-diagnostics')
    expect(within(card).getByText('本地服务状态')).toBeInTheDocument()
    expect(await within(card).findByTestId('local-service-status-badge')).toHaveTextContent('运行中')
    expect(within(card).getByText('桌面端托管')).toBeInTheDocument()
    expect(within(card).getByText('[auto-start] backend ready')).toBeInTheDocument()
    expect(card).toHaveTextContent(/内存里的最近 200 行运行日志/)
    expect(card).toHaveTextContent(/可能包含本机路径/)
    expect(screen.queryByRole('button', { name: /停止本地服务|重启本地服务/ })).not.toBeInTheDocument()
    expect(getBackendStatus).toHaveBeenCalledTimes(1)
  })

  it('shows the bounded diagnostic log directory and can clear it in desktop mode', async () => {
    renderPage(['/settings?tab=settings-service'])

    const card = screen.getByTestId('local-service-diagnostics')
    const directory = await within(card).findByText(
      '/home/tester/.local/share/com.zhifan.desktop/logs',
    )
    expect(directory).toBeInTheDocument()
    expect(card).toHaveTextContent(/当前保留 2 个文件，共 3\.0 KB/)
    expect(card).toHaveTextContent(/仅记录固定事件代码与计数/)
    expect(card).not.toHaveTextContent(/desktop-startup\.log/)

    fireEvent.click(within(card).getByRole('button', { name: '清除诊断日志' }))

    expect(await within(card).findByText('已清除 2 个日志文件')).toBeInTheDocument()
    expect(clearDiagnosticLogs).toHaveBeenCalledTimes(1)
    expect(getDiagnosticLogInfo).toHaveBeenCalledTimes(2)
  })

  it('probes current API_BASE_URL /health in web mode instead of hardcoded 8010', async () => {
    desktopMock.isTauri = false
    renderPage(['/settings?tab=settings-service'])

    const card = screen.getByTestId('local-service-diagnostics')
    expect(await within(card).findByTestId('local-service-status-badge')).toHaveTextContent('运行中')
    expect(within(card).getByText('网页模式')).toBeInTheDocument()
    expect(within(card).getByText('http://127.0.0.1:18015')).toBeInTheDocument()
    expect(within(card).getByText('网页模式下不生成桌面端本地诊断日志文件')).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: '清除诊断日志' })).toBeNull()
    expect(getBackendStatus).not.toHaveBeenCalled()
    expect(transportMock.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/health',
      timeoutMs: 2000,
    })
  })
})

describe('SettingsPage 信息层级', () => {
  it('把页面标题留在卡片之外，卡片只装分区内容', () => {
    renderPage()

    const heading = screen.getByRole('heading', { level: 1, name: '通用' })
    expect(heading.closest('.shadow-card')).toBeNull()
    expect(heading.closest('.bg-card')).toBeNull()
  })

  it('所有 5 个分类主内容均使用统一卡片样式且不叠卡中卡', () => {
    for (const section of [
      'settings-appearance',
      'settings-learning',
      'settings-data',
      'settings-service',
      'settings-about',
    ]) {
      const { unmount } = renderPage([`/settings?tab=${section}`])
      const el = document.getElementById(section)!
      expect(el.querySelectorAll('.shadow-card').length, section).toBeGreaterThanOrEqual(1)
      expect(el.querySelectorAll('.shadow-card .shadow-card'), section).toHaveLength(0)
      unmount()
    }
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
    expect(getCurrentDocumentFromStorage()?.id).toBe('doc_keep')

    const notice = await screen.findByTestId('layout-reset-notice')
    expect(notice).toHaveTextContent('已恢复默认布局')
    expect(notice).toHaveTextContent('不受影响')
    expect(notice.textContent).not.toMatch(/清空|删除/)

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

/**
 * #169 的 5 处视觉/交互缺陷（v1 只修这些，三区重排延后）。
 *
 * 缺陷本身有几条在更早的 UI 收敛里已经改掉，这里逐条钉住用户可见的结果，
 * 免得它们悄悄回潮：没取整的宽度、“假控件”、不等宽的主题卡、共用副标题。
 */
describe('SettingsPage #169 视觉缺陷', () => {
  /** 只留影响盒子宽高与内边距的类名：选中态的颜色差异不算尺寸差异。 */
  function layoutTokens(element: Element): string[] {
    return element.className
      .split(/\s+/)
      .filter((token) =>
        /^-?(w|h|min-w|min-h|max-w|max-h|p|px|py|pt|pr|pb|pl|flex|grow|shrink|basis|justify|items|content|self)-/.test(
          token,
        ),
      )
      .sort()
  }

  it('屏幕上不出现未取整的浮点数值', () => {
    setSidebarCollapsed(false)
    setAgentOpen(true)
    renderPage()

    // 缺陷原文：「右侧 AI 教练 已打开 311.61517536751944px」。
    expect(document.body.textContent ?? '').not.toMatch(/\d+\.\d+\s*px/)
    expect(screen.getByRole('radio', { name: '展开' })).toBeChecked()
    expect(screen.queryByText(/311\.6/)).toBeNull()
  })

  it('主题卡等宽：固定列网格，不再让第二行两个卡被拉宽', () => {
    renderPage()

    const group = screen.getByRole('radiogroup', { name: '外观主题' })
    expect(group.className).toContain('grid-cols-5')
    expect(group.className).not.toContain('flex-wrap')

    const cards = within(group).getAllByRole('radio')
    expect(cards).toHaveLength(5)
    // 等宽来自同一个列轨道 + 同一套尺寸类（选中态只允许差别在颜色/边框上）。
    expect(new Set(cards.map((card) => layoutTokens(card.parentElement!).join(' '))).size).toBe(1)
  })

  it('界面语言是说明文字，不是长得像下拉的假控件', () => {
    renderPage()

    const language = screen.getByTestId('interface-language')
    expect(language.textContent).toContain('简体中文')
    expect(language.tagName).toBe('P')
    // 没有可点的控件形态：无按钮/下拉，也没有边框胶囊。
    expect(within(language).queryAllByRole('button')).toHaveLength(0)
    expect(within(language).queryAllByRole('combobox')).toHaveLength(0)
    expect(screen.queryByRole('combobox', { name: /界面语言/ })).toBeNull()
    expect(language.className).not.toContain('border')
    expect(language.className).not.toContain('rounded-full')
  })

  it('五个分类不再共用一句副标题', () => {
    const headingBySection = {
      'settings-appearance': '通用',
      'settings-learning': 'AI 与模型',
      'settings-data': '数据与备份',
      'settings-service': '运行与诊断',
      'settings-about': '关于',
    } as const
    for (const section of [
      'settings-appearance',
      'settings-learning',
      'settings-data',
      'settings-service',
      'settings-about',
    ] as const) {
      const { unmount } = renderPage([`/settings?tab=${section}`])
      expect(screen.queryByText(/管理工作台偏好、模型接入与本机数据/), section).toBeNull()
      const header = screen.getByRole('heading', { level: 1, name: headingBySection[section] }).closest('header')
      expect(header?.querySelector('p'), section).toBeNull()
      unmount()
    }
  })
})


describe('通用设置接通实际偏好', () => {
  afterEach(() => setReadingFontSize(16))

  it('正文字号立即改变共用的资料阅读渲染器，不改变标题', () => {
    renderPage()
    render(<ReadingBlocks chunkId={null} reading={{
      documentId: 'material', contentRevisionId: 'revision', documentTitle: '资料',
      status: 'RESOLVED', limitations: [], blocks: [{
        id: 'body', text: '两段式提交', section: '事务', locationType: 'logical', chunkIds: [], sources: [],
      }],
    }} />)
    const group = screen.getByRole('radiogroup', { name: '正文字号' })
    const text = screen.getByText('两段式提交')
    expect(text).toHaveStyle({ fontSize: '16px' })
    fireEvent.click(within(group).getByRole('radio', { name: '20' }))
    expect(text).toHaveStyle({ fontSize: '20px' })
    expect(screen.getByRole('heading', { name: '通用', level: 1 })).not.toHaveStyle({ fontSize: '20px' })
    expect(window.localStorage.getItem('zhifan.chrome.reading-font-size:v1')).toBe('20')
  })

  it('教练面板设置复用外壳的开合，与原型未实现的选项区分', () => {
    renderPage()
    const coach = screen.getByRole('radiogroup', { name: '教练面板' })
    expect(within(coach).getByRole('radio', { name: '收起' })).toBeChecked()
    fireEvent.click(within(coach).getByRole('radio', { name: '展开' }))
    expect(getChromeLayout().agentOpen).toBe(true)
    expect(within(coach).queryByRole('radio', { name: '自动' })).not.toBeInTheDocument()
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
    expect(screen.getAllByText('尚未提供')).toHaveLength(2)
    fireEvent.click(within(coach).getByRole('radio', { name: '收起' }))
    expect(getChromeLayout().agentOpen).toBe(false)
  })
})
