import { render, screen, waitFor, within } from '@testing-library/react'
import { useRef } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.hoisted(() => {
  // `lib/version.ts` 读构建期注入的常量；设置页会引用它，先补上同名的测试值。
  Object.assign(globalThis, {
    __ZHIFAN_VERSION__: 'test',
    __ZHIFAN_CHANNEL__: 'test',
    __ZHIFAN_DISPLAY_VERSION__: 'test',
  })
})

import { SettingsLayout } from '@/components/settings/layout/SettingsLayout'
import { SettingsPage } from './SettingsPage'

/**
 * 「模型与提供商」标签挂的是自包含的 Agent Provider 区块：页面只决定它出现在哪个
 * 分区，不替它持有业务状态，也不再挂旧桌面配置卡（那是第二套 provider 事实）。
 *
 * 这个文件同时是这次改动的证伪用例：在旧实现上「Agent Provider」标题与运行时行都
 * 不会出现（旧页把 `/api/desktop/*` 的 DeepSeek 配置当成模型设置）。
 */

function stubBackend(
  capability: Record<string, unknown> = {
    runtime_ready: false,
    profile_ready: false,
    credential_configured: true,
    reason: 'no_runtime',
  },
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input))
      const json = (body: unknown) =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      if (url.pathname === '/api/agent/providers') return json({ providers: [] })
      if (url.pathname === '/api/agent/capability') {
        return json(capability)
      }
      if (url.pathname === '/api/agent/usage/daily') {
        return json({
          groupBy: 'day',
          from: '2026-11-07T00:00:00+00:00',
          to: '2026-11-14T00:00:00+00:00',
          buckets: [],
          totals: {
            calls: 0,
            measuredCalls: 0,
            unknownCalls: 0,
            partialCalls: 0,
            partial: false,
            usageSource: 'unknown',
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
        })
      }
      if (url.pathname === '/api/agent/usage/by-model') {
        return json({
          groupBy: 'model',
          from: '2026-11-07T00:00:00+00:00',
          to: '2026-11-14T00:00:00+00:00',
          buckets: [],
          totals: {
            calls: 0,
            measuredCalls: 0,
            unknownCalls: 0,
            partialCalls: 0,
            partial: false,
            usageSource: 'unknown',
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
        })
      }
      return new Response('', { status: 404 })
    }),
  )
}

/** 在真实设置布局里渲染：分类导航由布局拥有（S1）。 */
function LayoutHarness() {
  const mainRef = useRef<HTMLElement>(null)
  return <SettingsLayout mainRef={mainRef} />
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/settings?tab=settings-learning']}>
      <Routes>
        <Route element={<LayoutHarness />}>
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  stubBackend()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('SettingsPage provider section', () => {
  it('renders the self-contained Agent Provider block under AI 与模型', async () => {
    renderPage()

    expect(screen.getByRole('heading', { level: 1, name: 'AI 与模型' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'AI 与模型' })).toBeInTheDocument()
    // 分类导航是链接 + aria-current（S1 把 5 个横标签搬成左竖导航，内部 id 不变）。
    const nav = screen.getByRole('navigation', { name: '设置分类' })
    expect(within(nav).getByRole('link', { name: 'AI 与模型' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(await screen.findByRole('heading', { name: 'DeepSeek' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('agent-runtime-row')).toHaveTextContent('AI 对话暂不可用'))
  })

  // D-30：设置页此前自己从布尔字段推一遍「能不能跑」。旧服务端不带 `reason`
  // 时，缺模型路由会被读成「未填写密钥」，而用户去填密钥也跑不起来。
  it('在没有 reason 的旧服务端上把「缺模型路由」说成未配置模型，而不是未填写密钥', async () => {
    stubBackend({
      runtime_ready: true,
      profile_ready: false,
      credential_configured: false,
      reason: null,
    })
    renderPage()

    const row = await screen.findByTestId('agent-runtime-row')
    await waitFor(() => expect(row).toHaveTextContent('未配置模型'))
    expect(row).not.toHaveTextContent('未填写密钥')
  })
})
