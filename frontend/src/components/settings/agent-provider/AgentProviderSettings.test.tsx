import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  AgentCapability,
  AgentProvider,
  AgentUsageDailyReport,
} from '@/lib/api-types'
import { agentSession } from '@/lib/agent/session-store'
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
  agentSession.reset()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AgentProviderSettings (P1 grouped master-detail + honest auth state)', () => {
  it.each([
    {
      name: 'DeepSeek',
      kind: 'api_key',
      baseUrl: 'https://api.deepseek.com/v1',
      // 预设里唯一核对过的模型 id（官方 deepseek-chat / deepseek-reasoner）。
      candidates: ['deepseek-chat', 'deepseek-reasoner'],
      typedModel: null,
    },
    {
      // 没有核对过的 id 就不再给候选：用户必须自己填，或先用 /models 拉取。
      name: 'OpenCode Go',
      kind: 'subscription',
      baseUrl: 'https://opencode.ai/inference/go/openai/v1',
      candidates: [],
      typedModel: 'glm-5.3-flash',
    },
  ] as const)('saves the $name preset with its endpoint, an explicitly enabled model and key', async (preset) => {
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
          body: provider({
            name: preset.name,
            kind: preset.kind,
            baseUrl: preset.baseUrl,
            models: [{ id: modelId }],
            currentModelId: modelId,
          }),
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

    // 预设是推荐候选：不自动启用，用户逐个启用后才进请求体（#170）。
    expect(screen.queryByTestId('enabled-model-list')).toBeNull()
    expect(screen.getByText('还没有启用任何模型。从下方推荐中点「+」逐个启用，或在输入框里填写模型 ID；至少启用一个才能保存。')).toBeInTheDocument()
    // 没经过该服务商 /models 校验时，模型区明说「未验证」（#75/#153）。
    expect(screen.getByTestId('models-verified-state')).toHaveAttribute('data-verified', 'false')
    expect(screen.getByTestId('models-unverified-note')).toBeInTheDocument()

    const modelId = preset.typedModel ?? preset.candidates[0]
    if (preset.typedModel) {
      // 预设没有候选时只剩「自己填」这一条路，不预填任何猜测的 id。
      expect(screen.queryByTestId('recommended-model-list')).toBeNull()
      fireEvent.change(screen.getByLabelText('补充模型名称'), {
        target: { value: preset.typedModel },
      })
      fireEvent.click(screen.getByRole('button', { name: '添加' }))
    } else {
      const recommended = screen.getByTestId('recommended-model-list')
      expect(
        within(recommended)
          .getAllByRole('button')
          .map((button) => button.textContent?.trim()),
      ).toEqual([...preset.candidates])
      fireEvent.click(screen.getByRole('button', { name: `启用 ${modelId}` }))
    }
    expect(within(screen.getByTestId('enabled-model-list')).getAllByRole('listitem')).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/agent/providers' && c.method === 'POST')).toBe(true)
    })

    const postCall = calls.find((c) => c.path === '/api/agent/providers' && c.method === 'POST')!
    expect(postCall.body).toMatchObject({
      name: preset.name,
      kind: preset.kind,
      baseUrl: preset.baseUrl,
      protocol: 'openai-compatible',
      authMode: 'api_key',
      apiKey: 'sk-secret-value-123',
      currentModelId: modelId,
      models: [{ id: modelId }],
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

    // 切换到本地 Ollama：隐藏 API 密钥字段并显示本地已配置
    fireEvent.click(screen.getByRole('button', { name: /Ollama \(本地\)/ }))
    await screen.findByRole('heading', { name: 'Ollama (本地)' })
    expect(screen.getByTestId('detail-credential-state')).toHaveTextContent('本地已配置')
    expect(screen.queryByLabelText('API 密钥')).not.toBeInTheDocument()
  })

  it('probes models, enables one explicitly, and sets it as the default model', async () => {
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
      expect(screen.getByTestId('recommended-model-list')).toBeInTheDocument()
    })

    // 探测结果只进推荐候选：不点就不启用。
    expect(within(screen.getByTestId('recommended-model-list')).getByRole('button', { name: '启用 deepseek-v3' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '启用 deepseek-v3' }))
    fireEvent.click(screen.getByRole('button', { name: '设为默认 deepseek-v3' }))
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')).toBe(true)
    })

    const putCall = calls.find((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')!
    expect(putCall.body).toMatchObject({
      currentModelId: 'deepseek-v3',
      models: [{ id: 'deepseek-chat' }, { id: 'deepseek-reasoner' }, { id: 'deepseek-v3' }],
    })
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

  it('removes an enabled model, saves the shorter list, and does not refill it on reload', async () => {
    const threeModels = provider({
      models: [{ id: 'deepseek-chat' }, { id: 'deepseek-reasoner' }, { id: 'deepseek-v3' }],
      currentModelId: 'deepseek-chat',
    })
    let stored = threeModels
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [stored], activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/providers/deepseek' && call.method === 'PUT') {
        const body = call.body as { models: { id: string }[]; currentModelId: string | null }
        stored = provider({ models: body.models, currentModelId: body.currentModelId })
        return { body: stored }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    const first = render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })

    // 每个已启用模型都有自己的移除入口，和「设为默认」分开。
    fireEvent.click(screen.getByRole('button', { name: '移除 deepseek-reasoner' }))
    expect(screen.queryByRole('button', { name: '设为默认 deepseek-reasoner' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => {
      expect(calls.some((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')).toBe(true)
    })
    const putCall = calls.find((c) => c.path === '/api/agent/providers/deepseek' && c.method === 'PUT')!
    expect(putCall.body).toMatchObject({
      currentModelId: 'deepseek-chat',
      models: [{ id: 'deepseek-chat' }, { id: 'deepseek-v3' }],
    })

    // 「重进页面」= 用后端真实保存后的配置重新挂载，被移除的模型不能回填。
    first.unmount()
    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })
    const enabled = within(screen.getByTestId('enabled-model-list')).getAllByRole('listitem')
    expect(enabled.map((row) => row.getAttribute('data-model-id'))).toEqual([
      'deepseek-chat',
      'deepseek-v3',
    ])
  })

  it('filters both the enabled and recommended lists by model id', async () => {
    // 候选只能来自该服务商 `/models` 的真实返回：预设不再自带未核对的 id，
    // 所以这里真的跑一次「测试连接并获取模型」（#75/#153）。
    const served = [
      'deepseek-chat',
      'deepseek-reasoner',
      'qwen4-max',
      'qwen4-flash',
      'qwen4-mini',
      'glm-5.3',
      'glm-5.3-flash',
      'kimi-k3',
      'kimi-k3.1-pro',
      'mini-max-m3.1',
      'mimo-v2.6-flash',
    ]
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [provider()], activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability } }
      }
      if (call.path === '/api/agent/providers/deepseek/test' && call.method === 'POST') {
        return {
          body: {
            reachable: true,
            httpStatus: 200,
            latencyMs: 40,
            modelIds: served,
            message: 'HTTP 200，模型列表可访问（未验证对话）',
            chatVerified: false,
            chatHttpStatus: null,
            chatMessage: '模型列表可访问，未验证对话（不会产生模型用量）',
            providerId: 'deepseek',
            providerName: 'DeepSeek',
            modelId: 'deepseek-chat',
            modelsEndpoint: 'api.deepseek.com/v1/models',
            authDelivery: 'sent',
          },
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })

    // 没有拉取过清单时先明说未验证，也不给任何候选。
    expect(screen.getByTestId('models-verified-state')).toHaveAttribute('data-verified', 'false')
    expect(screen.queryByTestId('recommended-model-list')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /测试连接并获取模型/ }))
    await waitFor(() => {
      expect(screen.getByTestId('models-verified-state')).toHaveAttribute('data-verified', 'true')
    })
    expect(screen.queryByTestId('models-unverified-note')).toBeNull()

    // 11 个服务端模型去掉两个已启用的，剩下 9 个候选，超过阈值才出现搜索框。
    const recommended = screen.getByTestId('recommended-model-list')
    expect(within(recommended).getAllByRole('button')).toHaveLength(9)
    expect(within(recommended).queryByRole('button', { name: '启用 hu' })).toBeNull()

    fireEvent.click(within(recommended).getByRole('button', { name: '启用 qwen4-max' }))
    const search = screen.getByLabelText('搜索模型')
    // 大小写不敏感；用完整 id 过滤，让候选恰好为空（qwen4-flash 之类不匹配）。
    fireEvent.change(search, { target: { value: 'QWEN4-MAX' } })

    const enabled = within(screen.getByTestId('enabled-model-list')).getAllByRole('listitem')
    expect(enabled.map((row) => row.getAttribute('data-model-id'))).toEqual(['qwen4-max'])
    // 过滤后没有候选就不渲染推荐区，而不是渲染一个空壳。
    expect(screen.queryByTestId('recommended-model-list')).toBeNull()

    fireEvent.change(search, { target: { value: 'zzz-nothing' } })
    expect(screen.getByText(/没有匹配的模型 ID/)).toBeInTheDocument()
    expect(screen.queryByTestId('enabled-model-list')).toBeNull()
  })

  it('distinguishes configured, models-reachable, chat-verified (with usage warning), and run-failed states', async () => {
    const deepseek = provider()
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [deepseek], activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/providers/deepseek/test' && call.method === 'POST') {
        const body = (call.body ?? {}) as { verifyChat?: boolean }
        if (body.verifyChat === false) {
          return {
            body: {
              reachable: true,
              httpStatus: 200,
              latencyMs: 30,
              modelIds: ['deepseek-chat'],
              message: 'HTTP 200，模型列表可访问（未验证对话）',
              chatVerified: false,
              chatHttpStatus: null,
              chatMessage: '模型列表可访问，未验证对话',
              providerId: 'deepseek',
              providerName: 'DeepSeek',
              modelId: 'deepseek-chat',
              endpoint: 'api.deepseek.com/v1',
            },
          }
        }
        return {
          body: {
            reachable: true,
            httpStatus: 200,
            latencyMs: 55,
            modelIds: ['deepseek-chat'],
            message: 'HTTP 200，对话可用',
            chatVerified: true,
            chatHttpStatus: 200,
            chatMessage: 'HTTP 200，对话可用',
            providerId: 'deepseek',
            providerName: 'DeepSeek',
            modelId: 'deepseek-chat',
            endpoint: 'api.deepseek.com/v1',
          },
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })

    // 1) Configured only: must NOT claim ready before verification.
    const runtimeRow = screen.getByTestId('agent-runtime-row')
    expect(runtimeRow).toHaveTextContent('已配置（未验证对话）')
    expect(runtimeRow.textContent).not.toContain('AI 教练已就绪')
    expect(screen.getByText(/max_tokens=1.*可能产生少量模型用量/)).toBeInTheDocument()

    // 2) Models probe only: verifyChat=false, status becomes models-reachable.
    fireEvent.click(screen.getByRole('button', { name: /测试连接并获取模型/ }))
    await waitFor(() => {
      expect(runtimeRow).toHaveTextContent('模型列表可访问')
    })
    expect(calls.filter((c) => c.path === '/api/agent/providers/deepseek/test')[0].body).toEqual({
      verifyChat: false,
    })

    // 3) Explicit chat verification: verifyChat=true, status becomes chat-verified.
    fireEvent.click(screen.getByRole('button', { name: '验证对话' }))
    await waitFor(() => {
      expect(runtimeRow).toHaveTextContent('对话已验证')
    })
    expect(calls.filter((c) => c.path === '/api/agent/providers/deepseek/test')[1].body).toEqual({
      verifyChat: true,
    })
  })

  it('shows recent run failure on the status card instead of claiming ready', async () => {
    const deepseek = provider()
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [deepseek], activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'deepseek' } }
      }
      if (call.path === '/api/agent/runs' && call.method === 'POST') {
        return {
          status: 202,
          body: {
            runId: 'run_fail_1',
            conversationId: 'conv_1',
            state: 'failed',
            runtimeKind: 'dsh',
            finishReason: 'error',
            errorCode: 'AUTH_INVALID',
            errorMessage: 'HTTP 401: Invalid API Key [provider=DeepSeek/deepseek, model=deepseek-chat, endpoint=api.deepseek.com/v1]',
            httpStatus: 401,
            providerCode: 'AUTH',
            lastSeq: 1,
            createdAt: '2026-12-01T00:00:00+00:00',
            updatedAt: '2026-12-01T00:00:00+00:00',
          },
        }
      }
      if (call.path === '/api/conversations/conv_1/messages') {
        return { body: { messages: [] } }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    await agentSession.send('你好')
    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'DeepSeek' })

    const runtimeRow = screen.getByTestId('agent-runtime-row')
    expect(runtimeRow).toHaveTextContent('最近运行失败')
    expect(runtimeRow).toHaveTextContent('endpoint=api.deepseek.com/v1')
  })

  it('does not misreport local keyless providers as credential_unreadable when credentialReadable is false', async () => {
    const ollama = provider({
      providerId: 'ollama',
      name: 'Ollama (本地)',
      baseUrl: 'http://127.0.0.1:11434/v1',
      credentialConfigured: false,
      credentialMasked: null,
      authMode: 'local_no_key',
      authStatus: 'ready_keyless_local',
      authentication_ready: true,
    })
    stubBackend((call) => {
      if (call.path === '/api/agent/providers') {
        return { body: { providers: [ollama], activeProviderId: 'ollama' } }
      }
      if (call.path === '/api/agent/capability') {
        return {
          body: {
            runtime_ready: true,
            profile_ready: true,
            credential_configured: true,
            reason: null,
            activeProviderId: 'ollama',
            authMode: 'local_no_key',
            authStatus: 'ready_keyless_local',
            credentialConfigured: false,
            credentialReadable: false,
            authentication_ready: true,
          },
        }
      }
      if (call.path.startsWith('/api/agent/usage/')) {
        return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
      }
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Ollama (本地)' })
    expect(screen.getByTestId('agent-runtime-row')).toHaveTextContent('已配置本地模型（未验证对话）')
  })
})

/**
 * #413：点中 ≠ 启用、失败归因，以及启动探测的第一屏。
 *
 * 三件用户看得见的事被钉住：
 * 1. 点左侧卡片只是「看」，不改默认服务商；要改默认必须按「启用并保存」；
 * 2. 改了默认模型没保存要明说，切走前拦一次；
 * 3. 一次失败属于某个服务商。切到别的服务商后，旧失败不得冒充新状态。
 */
describe('AgentProviderSettings 启用语义与失败归因 (#413)', () => {
  const alpha = provider({
    providerId: 'alpha-gw',
    name: 'Alpha 网关',
    baseUrl: 'https://alpha.example.invalid/v1',
    models: [{ id: 'alpha-1' }, { id: 'alpha-2' }],
    currentModelId: 'alpha-1',
  })
  const beta = provider({
    providerId: 'beta-gw',
    name: 'Beta 网关',
    baseUrl: 'https://beta.example.invalid/v1',
    models: [{ id: 'beta-1' }],
    currentModelId: 'beta-1',
  })

  function usage(call: Call): Reply {
    return { body: { ...emptyUsage, groupBy: call.path.endsWith('by-model') ? 'model' : 'day' } }
  }

  it('lets a card click only browse, and says so instead of relying on small print', async () => {
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha, beta], activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'alpha-gw' } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Alpha 网关' })

    fireEvent.click(screen.getByRole('button', { name: /Beta 网关/ }))
    await screen.findByRole('heading', { name: 'Beta 网关' })

    // 「看」不是「用」：没有任何选择写入。
    expect(calls.some((call) => call.path === '/api/agent/active-provider')).toBe(false)
    expect(screen.queryByTestId('detail-active-badge')).toBeNull()

    // 界面上直接写明这是查看态，以及启用入口在哪。
    expect(screen.getByTestId('view-only-notice')).toHaveTextContent('未启用')
    expect(screen.getByRole('button', { name: '启用并保存' })).toBeInTheDocument()
  })

  it('activates the browsed provider with the same click that saves it', async () => {
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha, beta], activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/providers/beta-gw' && call.method === 'PUT') {
        return { body: beta }
      }
      if (call.path === '/api/agent/active-provider') {
        return { body: { activeProviderId: 'beta-gw' } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Alpha 网关' })

    fireEvent.click(screen.getByRole('button', { name: /Beta 网关/ }))
    await screen.findByRole('heading', { name: 'Beta 网关' })
    fireEvent.click(screen.getByRole('button', { name: '启用并保存' }))

    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({
          method: 'PUT',
          path: '/api/agent/active-provider',
          body: { providerId: 'beta-gw' },
        }),
      ),
    )
    // 保存先落地，再写选择：不能出现「默认已切、配置没存」的中间态。
    const paths = calls.map((call) => `${call.method} ${call.path}`)
    expect(paths.indexOf('PUT /api/agent/providers/beta-gw')).toBeLessThan(
      paths.indexOf('PUT /api/agent/active-provider'),
    )
  })

  it('marks a provider that came from the old desktop config', async () => {
    const migrated = provider({
      providerId: 'mimo-gw',
      name: 'MiMo 网关',
      baseUrl: 'https://mimo.example.invalid/v1',
      source: 'legacy_migration',
    })
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [migrated, alpha], activeProviderId: 'mimo-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'mimo-gw' } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'MiMo 网关' })
    expect(screen.getByTestId('legacy-source-badge')).toHaveTextContent('来自旧版配置')

    // 用户自己建的服务商不带这个来源标注。
    fireEvent.click(screen.getByRole('button', { name: /Alpha 网关/ }))
    await screen.findByRole('heading', { name: 'Alpha 网关' })
    expect(screen.queryByTestId('legacy-source-badge')).toBeNull()
  })

  it('says a changed default model is not saved, and stops the switch once', async () => {
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha, beta], activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'alpha-gw' } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Alpha 网关' })
    expect(screen.queryByTestId('dirty-notice')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '设为默认 alpha-2' }))
    expect(screen.getByTestId('dirty-notice')).toHaveTextContent('未保存')

    fireEvent.click(screen.getByRole('button', { name: /Beta 网关/ }))

    // 拦一次：人还留在 Alpha，丢弃是显式选择。
    expect(screen.getByRole('heading', { name: 'Alpha 网关' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Beta 网关' })).toBeNull()
    const guard = screen.getByTestId('unsaved-switch-guard')
    expect(guard).toHaveTextContent('未保存')

    fireEvent.click(within(guard).getByRole('button', { name: '丢弃改动并切换' }))
    await screen.findByRole('heading', { name: 'Beta 网关' })
  })

  it('names the failed provider and never lets its failure stand in for another one', async () => {
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha, beta], activeProviderId: 'beta-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'beta-gw' } }
      }
      if (call.path === '/api/agent/runs' && call.method === 'POST') {
        return {
          status: 202,
          body: {
            runId: 'run_fail_alpha',
            conversationId: 'conv_alpha',
            state: 'failed',
            runtimeKind: 'dsh',
            finishReason: 'error',
            errorCode: 'AUTH_INVALID',
            errorMessage:
              'HTTP 401: Invalid API Key [provider=Alpha 网关/alpha-gw, model=alpha-1, endpoint=alpha.example.invalid/v1]',
            httpStatus: 401,
            providerCode: 'AUTH',
            lastSeq: 1,
            createdAt: '2026-12-01T00:00:00+00:00',
            updatedAt: '2026-12-01T00:00:00+00:00',
          },
        }
      }
      if (call.path === '/api/conversations/conv_alpha/messages') {
        return { body: { messages: [] } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    // 会话里最近一次失败属于 alpha-gw，而默认服务商已经是 beta-gw。
    await agentSession.send('你好')

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Beta 网关' })

    const runtimeRow = screen.getByTestId('agent-runtime-row')
    expect(runtimeRow).not.toHaveTextContent('最近运行失败')
    expect(runtimeRow.textContent).not.toContain('alpha.example.invalid/v1')
  })

  it('points at the provider a failed run actually belongs to', async () => {
    stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha], activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return { body: { ...readyCapability, activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/runs' && call.method === 'POST') {
        return {
          status: 202,
          body: {
            runId: 'run_fail_alpha',
            conversationId: 'conv_alpha',
            state: 'failed',
            runtimeKind: 'dsh',
            finishReason: 'error',
            errorCode: 'AUTH_INVALID',
            errorMessage:
              'HTTP 401: Invalid API Key [provider=Alpha 网关/alpha-gw, model=alpha-1, endpoint=alpha.example.invalid/v1]',
            httpStatus: 401,
            providerCode: 'AUTH',
            lastSeq: 1,
            createdAt: '2026-12-01T00:00:00+00:00',
            updatedAt: '2026-12-01T00:00:00+00:00',
          },
        }
      }
      if (call.path === '/api/conversations/conv_alpha/messages') {
        return { body: { messages: [] } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    await agentSession.send('你好')

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Alpha 网关' })

    const runtimeRow = screen.getByTestId('agent-runtime-row')
    expect(runtimeRow).toHaveTextContent('最近运行失败')
    // 点名失败归属：不是在长句话里碰巧出现服务商名字。
    expect(screen.getByTestId('run-failure-provider')).toHaveTextContent('Alpha 网关')
  })

  it('shows a refused startup probe on the first screen and offers the switch', async () => {
    const calls = stubBackend((call) => {
      if (call.path === '/api/agent/providers' && call.method === 'GET') {
        return { body: { providers: [alpha, beta], activeProviderId: 'alpha-gw' } }
      }
      if (call.path === '/api/agent/capability') {
        return {
          body: {
            ...readyCapability,
            activeProviderId: 'alpha-gw',
            providerConnectivity: {
              status: 'unreachable',
              providerId: 'alpha-gw',
              providerName: 'Alpha 网关',
              httpStatus: 401,
              message: 'the provider answered HTTP 401: Invalid API Key',
              checkedAt: '2026-12-01T00:00:00+00:00',
            },
          },
        }
      }
      if (call.path === '/api/agent/active-provider') {
        return { body: { activeProviderId: 'beta-gw' } }
      }
      if (call.path.startsWith('/api/agent/usage/')) return usage(call)
      return { status: 404 }
    })

    render(<AgentProviderSettings />)
    await screen.findByRole('heading', { name: 'Alpha 网关' })

    // 第一屏就点名：配置齐全，但这家连不通。
    const runtimeRow = screen.getByTestId('agent-runtime-row')
    expect(runtimeRow).toHaveTextContent('Alpha 网关')
    expect(runtimeRow).toHaveTextContent('401')

    const banner = screen.getByTestId('agent-switch-suggestion')
    expect(banner).toHaveTextContent('Alpha 网关')
    expect(banner).toHaveTextContent('Beta 网关')
    fireEvent.click(within(banner).getByRole('button', { name: '设为默认并启用' }))

    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'PUT',
        path: '/api/agent/active-provider',
        query: expect.anything(),
        body: { providerId: 'beta-gw' },
      }),
    )
  })
})
