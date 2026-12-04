import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { AgentProvider, AgentProviderRequest } from '@/lib/api-types'
import { ProviderDetailForm } from './ProviderDetailForm'

/**
 * #212（裁决 2026-11-29）：在高级「模型清单」里删掉当前默认模型后，保存不拦人——
 * 自动改选清单里的第一个并告知用户。
 *
 * 这里钉的是三件用户可见的事：
 * 1. 保存真的发出去（请求体里的默认模型在启用集合内）；
 * 2. 默认读数不再显示一个已被删掉的 id，而是显示保存后会生效的那个；
 * 3. 自动改选必须告知用户（「默认模型已从 X 改为 Y」），且复用同一条 `role="status"` 通道。
 */

type Call = { method: string; path: string; body: unknown }

function stubBackend(reply: (call: Call) => { status?: number; body?: unknown }): Call[] {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input))
      const rawBody = typeof init?.body === 'string' ? init.body : undefined
      const call: Call = {
        method: (init?.method ?? 'GET').toUpperCase(),
        path: url.pathname,
        body: rawBody ? (JSON.parse(rawBody) as unknown) : undefined,
      }
      calls.push(call)
      const response = reply(call)
      const status = response.status ?? 200
      const body = status === 204 ? null : response.body === undefined ? '' : JSON.stringify(response.body)
      return new Response(body, { status, headers: { 'Content-Type': 'application/json' } })
    }),
  )
  return calls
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

function readoutText(): string {
  return screen.getByTestId('default-model-readout').textContent ?? ''
}

function saveAttempts(calls: Call[]): Call[] {
  return calls.filter((call) => call.method === 'PUT' || call.method === 'POST')
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ProviderDetailForm 默认模型', () => {
  it('saves the first remaining model and says the default changed', async () => {
    const calls = stubBackend((call) => {
      if (call.method === 'PUT' && call.path === '/api/agent/providers/deepseek') {
        const body = call.body as AgentProviderRequest
        return { body: provider({ models: body.models, currentModelId: body.currentModelId }) }
      }
      return { status: 404 }
    })
    const onSaved = vi.fn()

    render(<ProviderDetailForm provider={provider()} onSaved={onSaved} onDeleted={vi.fn()} />)
    expect(readoutText()).toBe('默认：deepseek-chat')

    // 高级「模型清单」里删掉当前默认模型。
    fireEvent.click(screen.getByRole('button', { name: '高级连接参数' }))
    fireEvent.change(screen.getByLabelText('模型清单（每行一个）'), {
      target: { value: 'deepseek-reasoner' },
    })

    // 读数不再挂着已被删掉的 id，而是显示保存后真正会生效的那个。
    expect(readoutText()).toBe('默认：deepseek-reasoner')

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(saveAttempts(calls)).toHaveLength(1)
    })
    const body = saveAttempts(calls)[0].body as AgentProviderRequest
    const enabledIds = body.models.map((model) => model.id)
    expect(enabledIds).toEqual(['deepseek-reasoner'])
    expect(body.currentModelId).toBe('deepseek-reasoner')
    expect(enabledIds).toContain(body.currentModelId)

    // 自动改选必须说出来，否则用户以为默认模型是自己变的。
    const notice = await screen.findByTestId('saved-notice')
    expect(notice).toHaveAttribute('role', 'status')
    expect(notice).toHaveAttribute('aria-live', 'polite')
    expect(notice).toHaveTextContent('配置已保存')
    expect(notice).toHaveTextContent('默认模型已从 deepseek-chat 改为 deepseek-reasoner')
    expect(onSaved).toHaveBeenCalledTimes(1)

    // 不再有第二套提示通道：同一件事只走一条 role="status"。
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says nothing about the default when it is still enabled', async () => {
    const calls = stubBackend(() => ({ body: provider() }))

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    const notice = await screen.findByTestId('saved-notice')
    expect(notice).toHaveTextContent('配置已保存')
    expect(notice.textContent).not.toContain('默认模型已从')
    expect((saveAttempts(calls)[0].body as AgentProviderRequest).currentModelId).toBe('deepseek-chat')
  })

  it('does not present a stored default that is already missing from the model list', () => {
    stubBackend(() => ({ status: 404 }))

    render(
      <ProviderDetailForm
        provider={provider({ models: [{ id: 'deepseek-reasoner' }], currentModelId: 'deepseek-chat' })}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    )

    expect(readoutText()).toBe('默认：deepseek-reasoner')
    expect(screen.queryByText(/deepseek-chat/)).toBeNull()
  })

  it('announces the new default when removing the default via the remove button, matching textarea removal', async () => {
    const calls = stubBackend((call) => {
      if (call.method === 'PUT' && call.path === '/api/agent/providers/deepseek') {
        const body = call.body as AgentProviderRequest
        return { body: provider({ models: body.models, currentModelId: body.currentModelId }) }
      }
      return { status: 404 }
    })

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '移除 deepseek-chat' }))

    expect(readoutText()).toBe('默认：deepseek-reasoner')

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    await waitFor(() => {
      expect(saveAttempts(calls)).toHaveLength(1)
    })
    const body = saveAttempts(calls)[0].body as AgentProviderRequest
    expect(body.models.map((m) => m.id)).toEqual(['deepseek-reasoner'])
    expect(body.currentModelId).toBe('deepseek-reasoner')

    const notice = await screen.findByTestId('saved-notice')
    expect(notice).toHaveTextContent('默认模型已从 deepseek-chat 改为 deepseek-reasoner')
  })

  it('keeps the auto-selected default if the deleted default is added back before saving', async () => {
    const calls = stubBackend((call) => {
      if (call.method === 'PUT' && call.path === '/api/agent/providers/deepseek') {
        const body = call.body as AgentProviderRequest
        return { body: provider({ models: body.models, currentModelId: body.currentModelId }) }
      }
      return { status: 404 }
    })

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '高级连接参数' }))
    fireEvent.change(screen.getByLabelText('模型清单（每行一个）'), {
      target: { value: 'deepseek-reasoner' },
    })
    expect(readoutText()).toBe('默认：deepseek-reasoner')

    fireEvent.change(screen.getByLabelText('补充模型名称'), {
      target: { value: 'deepseek-chat' },
    })
    fireEvent.click(screen.getByRole('button', { name: '添加' }))

    expect(readoutText()).toBe('默认：deepseek-reasoner')

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => {
      expect(saveAttempts(calls)).toHaveLength(1)
    })
    const body = saveAttempts(calls)[0].body as AgentProviderRequest
    expect(body.currentModelId).toBe('deepseek-reasoner')
  })

  it('shows the first enabled model as default when currentModelId is null so UI matches the request', () => {
    stubBackend(() => ({ status: 404 }))

    render(
      <ProviderDetailForm
        provider={provider({ models: [{ id: 'm1' }, { id: 'm2' }], currentModelId: null })}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    )

    expect(readoutText()).toBe('默认：m1')
  })

  it('blocks saving with a visible role=alert validation error when no models remain', () => {
    const calls = stubBackend(() => ({ status: 404 }))

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '高级连接参数' }))
    const textarea = screen.getByLabelText('模型清单（每行一个）')
    fireEvent.change(textarea, { target: { value: '' } })

    expect(readoutText()).toBe('默认：未设置')
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    expect(saveAttempts(calls)).toHaveLength(0)
    expect(textarea).toHaveAttribute('aria-invalid', 'true')
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('请至少添加一个模型')
  })
})

/**
 * #75/#153：地址变更与「当前启用」在编辑区的可见性。
 *
 * 三件用户可见的事被钉住：
 * 1. 改了服务地址且没有重新填 Key 时，编辑区先说清后果（保存会被拒绝），
 *    后端的拒绝原因原样呈现，而不是一句「配置不合法」；
 * 2. 模型区在没有经过 `/models` 校验时不给「已可用」的外观；
 * 3. 编辑区说明「当前启用」的是哪个服务商，避免测一个、对话打到另一个。
 */
describe('ProviderDetailForm 地址变更与启用归属', () => {
  it('asks for the key again when the address moves, and shows the backend reason', async () => {
    const calls = stubBackend((call) => {
      if (call.method === 'PUT' && call.path === '/api/agent/providers/deepseek') {
        return {
          status: 400,
          body: {
            detail: {
              code: 'MODEL_CAPABILITY_UNSUPPORTED',
              reason: 'CREDENTIAL_REQUIRES_REENTRY',
              message: '服务地址已变更（https://api.deepseek.com/v1 → https://proxy.invalid/v1）',
            },
          },
        }
      }
      return { status: 404 }
    })

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    // 地址没动：不提示重填。
    expect(screen.queryByTestId('key-reentry-notice')).toBeNull()

    fireEvent.change(screen.getByLabelText('服务地址'), {
      target: { value: 'https://proxy.invalid/v1' },
    })

    const notice = screen.getByTestId('key-reentry-notice')
    expect(notice).toHaveTextContent('服务地址已变更')
    expect(notice).toHaveTextContent('重新填写 API 密钥')

    // 地址变了但没填 Key：请求仍然发出去，由后端拒绝（规则只有一个所有者）。
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => {
      expect(calls.filter((call) => call.method === 'PUT')).toHaveLength(1)
    })
    expect((calls[0].body as AgentProviderRequest).apiKey).toBeUndefined()
    expect((calls[0].body as AgentProviderRequest).baseUrl).toBe('https://proxy.invalid/v1')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('已保存的密钥只对原地址有效')
    expect(alert).toHaveTextContent('请重新填写 API 密钥后再保存')
  })

  it('drops the re-entry notice once a new key is typed', () => {
    stubBackend(() => ({ status: 404 }))

    render(<ProviderDetailForm provider={provider()} onSaved={vi.fn()} onDeleted={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('服务地址'), {
      target: { value: 'https://proxy.invalid/v1' },
    })
    expect(screen.getByTestId('key-reentry-notice')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('API 密钥'), {
      target: { value: 'sk-new-value' },
    })
    expect(screen.queryByTestId('key-reentry-notice')).toBeNull()
  })

  it('shows no "ready" look for models that the provider has not been asked about', () => {
    stubBackend(() => ({ status: 404 }))

    render(
      <ProviderDetailForm
        provider={null}
        preset={{
          id: 'opencode-go',
          group: '国际主流',
          name: 'OpenCode Go',
          kind: 'subscription',
          baseUrl: 'https://opencode.ai/inference/go/openai/v1',
          protocol: 'openai-compatible',
          authMode: 'api_key',
        }}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
        onCancelNew={vi.fn()}
      />,
    )

    expect(screen.getByTestId('models-verified-state')).toHaveAttribute('data-verified', 'false')
    expect(screen.getByTestId('models-verified-state')).toHaveTextContent('未验证')
    expect(screen.getByTestId('models-unverified-note')).toBeInTheDocument()
    // 预设没有核对过的模型 id，所以一个候选都不预填。
    expect(screen.queryByTestId('recommended-model-list')).toBeNull()
  })

  it('names which provider a run would actually use', () => {
    stubBackend(() => ({ status: 404 }))

    const { unmount } = render(
      <ProviderDetailForm
        provider={provider()}
        isActiveProvider={false}
        activeProviderName="OpenCode Go"
        onSetActive={async () => true}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    )
    expect(screen.getByTestId('detail-active-context')).toHaveTextContent(
      '当前启用的是「OpenCode Go」',
    )
    // #413：主按钮现在把「保存」与「启用」合并成一件事，文案必须跟上。
    expect(screen.getByRole('button', { name: '启用并保存' })).toBeInTheDocument()
    expect(screen.getByTestId('view-only-notice')).toHaveTextContent('查看中 · 未启用')

    unmount()
    render(
      <ProviderDetailForm
        provider={provider()}
        isActiveProvider
        activeProviderName="DeepSeek"
        onSetActive={async () => true}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
      />,
    )
    expect(screen.getByTestId('detail-active-context')).toHaveTextContent(
      '当前启用：教练、出题与 OpenUI 都走这个服务商',
    )
    // 已经是默认：按钮回到单纯的保存，不重复写一遍选择。
    expect(screen.getByRole('button', { name: '保存配置' })).toBeInTheDocument()
    expect(screen.queryByTestId('view-only-notice')).toBeNull()
  })
})

/**
 * #413：填好 base_url + key 之后应该自动试一次 `/models`。
 *
 * 这三件事一起钉住：防抖（连打三次字段只发一次）、失败要说清原因、
 * 失败之后能手动重试而不是刷新页面重来。
 */
describe('ProviderDetailForm 模型自动发现 (#413)', () => {
  it('probes the typed endpoint once, explains a refusal, and retries on demand', async () => {
    let attempt = 0
    const calls = stubBackend((call) => {
      if (call.method === 'POST' && call.path === '/api/agent/providers/probe') {
        attempt += 1
        if (attempt === 1) {
          return {
            body: {
              reachable: false,
              httpStatus: 401,
              latencyMs: 12,
              modelIds: [],
              message: 'the provider answered HTTP 401: Invalid API Key',
              providerId: 'alpha',
              providerName: 'Alpha',
              modelsEndpoint: 'alpha.example.invalid/v1/models',
              authDelivery: 'sent',
            },
          }
        }
        return {
          body: {
            reachable: true,
            httpStatus: 200,
            latencyMs: 20,
            modelIds: ['alpha-1', 'alpha-2'],
            message: 'HTTP 200，模型列表可访问（未验证对话）',
            providerId: 'alpha',
            providerName: 'Alpha',
            modelsEndpoint: 'alpha.example.invalid/v1/models',
            chatVerified: false,
            authDelivery: 'sent',
          },
        }
      }
      return { status: 404 }
    })

    render(
      <ProviderDetailForm
        provider={null}
        onSaved={vi.fn()}
        onDeleted={vi.fn()}
        onCancelNew={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText('名称'), { target: { value: 'Alpha' } })
    fireEvent.change(screen.getByLabelText('服务地址'), {
      target: { value: 'https://alpha.example.invalid/v1' },
    })
    fireEvent.change(screen.getByLabelText('API 密钥'), {
      target: { value: 'sk-test-not-a-real-key' },
    })

    const probes = () => calls.filter((call) => call.path === '/api/agent/providers/probe')
    // 防抖：三个字段的输入折叠成一次探测，且探的就是刚填进去的那份草稿。
    await waitFor(() => expect(probes()).toHaveLength(1), { timeout: 3000 })
    expect(probes()[0].body).toMatchObject({
      baseUrl: 'https://alpha.example.invalid/v1',
      apiKey: 'sk-test-not-a-real-key',
    })

    const notice = await screen.findByTestId('detail-probe')
    expect(notice).toHaveTextContent('401')

    fireEvent.click(screen.getByRole('button', { name: '重新获取模型' }))
    await waitFor(() => expect(probes()).toHaveLength(2), { timeout: 3000 })
    await screen.findByTestId('recommended-model-list')
  })
})
