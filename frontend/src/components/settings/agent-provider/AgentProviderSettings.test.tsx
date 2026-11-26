import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  AgentCapability,
  AgentProvider,
  AgentUsageDailyReport,
} from '@/lib/api-types'
import { AgentProviderSettings } from './AgentProviderSettings'

type Call = { method: string; path: string; query: URLSearchParams; body: unknown }
type Reply = { status?: number; body?: unknown }

function stubBackend(reply: (call: Call) => Reply): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input))
      const method = (init?.method ?? 'GET').toUpperCase()
      const rawBody = typeof init?.body === 'string' ? init.body : undefined
      const call: Call = {
        method,
        path: url.pathname,
        query: url.searchParams,
        body: rawBody ? (JSON.parse(rawBody) as unknown) : undefined,
      }
      calls.push(call)
      const response = reply(call)
      const status = response.status ?? 200
      const body = status === 204 ? null : response.body === undefined ? '' : JSON.stringify(response.body)
      return new Response(body, {
        status,
        headers: { 'Content-Type': 'application/json' },
      })
    }),
  )
  return calls
}

function leakedOutsideTextarea(root: HTMLElement, secret: string): boolean {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!node.nodeValue?.includes(secret)) continue
    if (node.parentElement?.closest('textarea')) continue
    return true
  }
  return false
}

function provider(overrides: Partial<AgentProvider> = {}): AgentProvider {
  return {
    providerId: 'deepseek',
    name: 'DeepSeek',
    kind: 'api_key',
    protocol: 'openai-compatible',
    baseUrl: 'https://api.deepseek.com/v1',
    models: [{ id: 'deepseek-chat' }, { id: 'deepseek-reasoner' }],
    currentModelId: 'deepseek-chat',
    credentialMasked: '••••••••',
    credentialConfigured: true,
    authMode: 'api_key',
    authStatus: 'ready',
    credentialReadable: true,
    authentication_ready: true,
    createdAt: '2026-11-13T00:00:00+00:00',
    updatedAt: '2026-11-13T00:00:00+00:00',
    ...overrides,
  }
}

const readyCapability: AgentCapability = {
  runtime_ready: true,
  profile_ready: true,
  credential_configured: true,
  reason: null,
  authMode: 'api_key',
  authStatus: 'ready',
  credentialConfigured: true,
  credentialReadable: true,
  authentication_ready: true,
}

const emptyTotals = {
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
}

const emptyUsage: AgentUsageDailyReport = {
  groupBy: 'day',
  from: '2026-11-07T00:00:00+00:00',
  to: '2026-11-14T00:00:00+00:00',
  buckets: [],
  totals: emptyTotals,
}

beforeEach(() => {
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
  }
  if (!HTMLDialogElement.prototype.close) {
    HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AgentProviderSettings (P1 grouped master-detail + honest auth state)', () => {
  it.each([
    {
      name: 'DeepSeek',
      kind: 'api_key',
      baseUrl: 'https://api.deepseek.com/v1',
      currentModelId: 'deepseek-flash',
    },
    {
      name: 'OpenCode Go',
      kind: 'subscription',
      baseUrl: 'https://opencode.ai/inference/go/openai/v1',
      currentModelId: 'glm-5.3-flash',
    },
  ] as const)('saves the $name preset with its endpoint, default model and key', async (preset) => {
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [], activeProviderId: null } }
      }
      if (call.path === '/api/agent/capability') {
        return {
          body: {
            runtime_ready: true,
            profile_ready: false,
            credential_configured: false,
            reason: 'no_profile',
            authStatus: 'disabled',
            authentication_ready: false,
          },
        }
      }
      if (call.path === '/api/agent/providers' && call.method === 'POST') {
        return {
          status: 201,
          body: provider({ ...preset, models: [{ id: preset.currentModelId }] }),
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    const { container } = render(<AgentProviderSettings />)

    await screen.findByRole('heading', { name: 'DeepSeek' })
    expect(screen.getByText('国内主流')).toBeInTheDocument()
    expect(screen.getByText('国际主流')).toBeInTheDocument()
    expect(screen.getByText('本地模型')).toBeInTheDocument()

    // 未保存的预设不放常驻禁用的测试连接按钮
    expect(screen.queryByRole('button', { name: /测试连接/ })).toBeNull()
    expect(screen.getByText('保存后可测试连接')).toBeInTheDocument()

    // 左侧列表不再用独立 max-h-96 内滚动条，且自定义服务商按钮在顶部固定区
    const sidebar = screen.getByTestId('provider-catalog-sidebar')
    expect(sidebar.innerHTML).not.toContain('max-h-96')
    expect(sidebar.innerHTML).not.toContain('overflow-y-auto')
    expect(within(sidebar).getByTestId('add-custom-provider')).toHaveTextContent('自定义服务商')

    if (preset.kind === 'subscription') {
      fireEvent.click(screen.getByRole('button', { name: /OpenCode Go/ }))
      await screen.findByRole('heading', { name: preset.name })
    }

    const keyInput = screen.getByLabelText('API 密钥')
    expect(keyInput).toHaveAttribute('autocomplete', 'new-password')

    fireEvent.change(keyInput, { target: { value: 'sk-secret-value-123' } })
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/agent/providers' && c.method === 'POST')).toBe(true)
    })

    const postCall = calls.find((c) => c.path === '/api/agent/providers' && c.method === 'POST')!
    expect(postCall.body).toMatchObject({
      ...preset,
      protocol: 'openai-compatible',
      authMode: 'api_key',
      apiKey: 'sk-secret-value-123',
      models: expect.arrayContaining([{ id: preset.currentModelId }]),
    })
    expect(leakedOutsideTextarea(container, 'sk-secret-value-123')).toBe(false)
  })

  it('shows honest status for missing_credential, credential_unreadable, and local_no_key', async () => {
    const unreadable = provider({
      providerId: 'openai',
      name: 'OpenAI',
      baseUrl: 'https://api.openai.com/v1',
      credentialConfigured: true,
      credentialReadable: false,
      authMode: 'api_key',
      authStatus: 'credential_unreadable',
      authentication_ready: false,
    })
    const localOllama = provider({
      providerId: 'ollama',
      name: 'Ollama (本地)',
      baseUrl: 'http://127.0.0.1:11434/v1',
      credentialConfigured: false,
      credentialMasked: null,
      authMode: 'local_no_key',
      authStatus: 'ready_keyless_local',
      authentication_ready: true,
      models: [{ id: 'qwen2.5:14b' }],
      currentModelId: 'qwen2.5:14b',
    })

    stubBackend((call) => {
      if (call.path === '/api/agent/providers') {
        return { body: { providers: [unreadable, localOllama], activeProviderId: 'openai' } }
      }
      if (call.path === '/api/agent/capability') {
        return {
          body: {
            runtime_ready: true,
            profile_ready: true,
            credential_configured: false,
            reason: 'no_credential',
            activeProviderId: 'openai',
            authMode: 'api_key',
            authStatus: 'credential_unreadable',
            credentialConfigured: true,
            credentialReadable: false,
            authentication_ready: false,
          },
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    render(<AgentProviderSettings />)

    await screen.findByRole('heading', { name: 'OpenAI' })
    expect(screen.getByTestId('agent-runtime-row')).toHaveTextContent('密钥不可读')
    expect(screen.getByTestId('detail-credential-state')).toHaveTextContent('密钥不可读')
    // 当前默认服务商使用状态徽章，不显示禁用的按钮
    expect(screen.getByTestId('detail-active-badge')).toHaveTextContent('当前默认')
    expect(screen.queryByRole('button', { name: '当前默认' })).toBeNull()

    // 切换到本地 Ollama：隐藏 API 密钥字段并显示本地就绪
    fireEvent.click(screen.getByRole('button', { name: /Ollama \(本地\)/ }))
    await screen.findByRole('heading', { name: 'Ollama (本地)' })
    expect(screen.getByTestId('detail-credential-state')).toHaveTextContent('本地就绪')
    expect(screen.queryByLabelText('API 密钥')).not.toBeInTheDocument()
  })

  it('probes models and lets user toggle probed model pills and set default model', async () => {
    const deepseek = provider()
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [deepseek], activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/providers/deepseek/test' && call.method === 'POST') {
        return {
          body: {
            reachable: true,
            httpStatus: 200,
            latencyMs: 42,
            modelIds: ['deepseek-chat', 'deepseek-v3'],
            message: '连接成功',
            authentication_ready: true,
          },
        }
      }
      if (call.path === '/api/agent/providers/deepseek' && call.method === 'PUT') {
        return {
          body: provider({
            models: [{ id: 'deepseek-chat' }, { id: 'deepseek-reasoner' }, { id: 'deepseek-v3' }],
            currentModelId: 'deepseek-v3',
          }),
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    render(<AgentProviderSettings />)

    await screen.findByRole('heading', { name: 'DeepSeek' })
    fireEvent.click(screen.getByRole('button', { name: /测试连接并获取模型/ }))

    await waitFor(() => {
      expect(screen.getByText('已获取到的模型（点按增删）：')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: '+ deepseek-v3' }))
    fireEvent.click(screen.getByRole('button', { name: 'deepseek-v3' }))
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')).toBe(true)
    })

    const putCall = calls.find((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')!
    expect((putCall.body as { currentModelId: string }).currentModelId).toBe('deepseek-v3')
  })

  it('imports providers from collapsed advanced config dialog without leaking keys', async () => {
    const deepseek = provider()
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [], activeProviderId: null } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { runtime_ready: true, profile_ready: false, credential_configured: false, reason: 'no_profile' } }
      }
      if (call.path === '/api/agent/providers' && call.method === 'POST') {
        return { status: 201, body: deepseek }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    const { container } = render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })

    // 顶部状态栏不应常驻工程化导入按钮，导入入口收在底部折叠区
    expect(within(screen.getByTestId('agent-runtime-row')).queryByRole('button')).toBeNull()

    const importDetails = screen.getByTestId('provider-advanced-import')
    fireEvent.click(within(importDetails).getByText('高级：从配置文件批量导入'))
    fireEvent.click(within(importDetails).getByRole('button', { name: '从文件批量导入' }))

    const dialog = screen.getByRole('dialog')
    const textarea = within(dialog).getByRole('textbox')
    fireEvent.change(textarea, {
      target: {
        value: JSON.stringify({
          providers: {
            deepseek: {
              baseUrl: 'https://api.deepseek.com/v1',
              api: 'openai-completions',
              apiKey: 'sk-imported-secret-999',
              models: [{ id: 'deepseek-chat' }],
            },
          },
        }),
      },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: '解析内容' }))
    await within(dialog).findByTestId('import-status-deepseek')
    fireEvent.click(within(dialog).getByRole('button', { name: /导入 1 个服务商/ }))

    await waitFor(() => {
      expect(within(dialog).getByText(/已导入/)).toBeInTheDocument()
    })
    expect(leakedOutsideTextarea(container, 'sk-imported-secret-999')).toBe(false)
  })
})
