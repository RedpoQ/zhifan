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
