import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { AgentProvider, AgentProviderRequest } from '@/lib/api-types'
import { ProviderDetailForm } from './ProviderDetailForm'

/**
 * #212：在高级「模型清单」里删掉当前默认模型后，`validateProviderForm` 会产出
 * 「默认模型必须在可用模型列表中」并拦下保存，但表单从没渲染过 `errors.currentModelId`，
 * 用户只看到按钮没反应；同时默认读数还回退成那个已经被删掉的 id。
 *
 * 这里钉的是两件用户可见的事：
 * 1. 拦下保存时原因可见（`role="alert"`）；
 * 2. 默认读数只显示仍属于启用集合的 id，否则显示「未设置」。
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
  it('keeps the save blocked but says why, then saves once a real default is chosen', async () => {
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

    // 高级「模型清单」里删掉当前默认模型——默认字段仍然是旧 id，没有任何提示。
    fireEvent.click(screen.getByRole('button', { name: '高级连接参数' }))
    fireEvent.change(screen.getByLabelText('模型清单（每行一个）'), {
      target: { value: 'deepseek-reasoner' },
    })

    // 不在清单里的 id 不得再被当作默认显示。
    expect(readoutText()).toBe('默认：未设置')

    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))

    // 拦下保存可以，但原因必须可见，不能静默。
    const alert = await screen.findByTestId('default-model-error')
    expect(alert).toHaveAttribute('role', 'alert')
    expect(alert).toHaveTextContent('默认模型必须在可用模型列表中')
    expect(saveAttempts(calls)).toHaveLength(0)
    expect(onSaved).not.toHaveBeenCalled()

    // 改正 = 在剩下的模型里明确选一个默认（键盘可达的按钮，不是自动顺延）。
    fireEvent.click(screen.getByRole('button', { name: '设为默认 deepseek-reasoner' }))
    expect(screen.queryByTestId('default-model-error')).toBeNull()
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
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledTimes(1)
    })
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

    expect(readoutText()).toBe('默认：未设置')
    expect(screen.queryByText(/deepseek-chat/)).toBeNull()
  })
})
