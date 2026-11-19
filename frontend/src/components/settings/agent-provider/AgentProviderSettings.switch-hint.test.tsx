import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { AgentCapability, AgentProvider } from '@/lib/api-types'
import { AgentProviderSettings } from './AgentProviderSettings'

/**
 * 设置页的切换建议条：用户给 OpenCode Go 填完密钥后，默认服务商可能仍是
 * 一个没有可用密钥的 DeepSeek。这里必须在设置页就把「设为默认」摆出来。
 */

const capability: AgentCapability = {
  runtime_ready: true,
  profile_ready: true,
  credential_configured: false,
  reason: 'no_credential',
  activeProviderId: 'deepseek',
  selectionReady: true,
  authMode: 'api_key',
  authStatus: 'credential_unreadable',
  credentialConfigured: true,
  credentialReadable: false,
  authentication_ready: false,
}

const providers = [
  {
    providerId: 'deepseek',
    name: 'DeepSeek',
    kind: 'api_key',
    protocol: 'openai-compatible',
    baseUrl: 'https://api.deepseek.com/v1',
    models: [{ id: 'deepseek-chat' }],
    currentModelId: 'deepseek-chat',
    credentialMasked: '••••••••',
    credentialConfigured: true,
    credentialReadable: false,
    authStatus: 'credential_unreadable',
    authMode: 'api_key',
    createdAt: '2026-11-18T00:00:00Z',
    updatedAt: '2026-11-18T00:00:00Z',
  },
  {
    providerId: 'opencode-go',
    name: 'OpenCode Go',
    kind: 'subscription',
    protocol: 'openai-compatible',
    baseUrl: 'https://opencode.ai/inference/go/openai/v1',
    models: [{ id: 'deepseek-v4.1-flash' }],
    currentModelId: 'deepseek-v4.1-flash',
    credentialMasked: '••••••••',
    credentialConfigured: true,
    credentialReadable: true,
    authStatus: 'ready',
    authMode: 'api_key',
    createdAt: '2026-11-19T00:00:00Z',
    updatedAt: '2026-11-19T00:00:00Z',
  },
] satisfies AgentProvider[]

const calls: { method: string; path: string; body: unknown }[] = []

beforeEach(() => {
  calls.length = 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input))
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    calls.push({ method, path: url.pathname, body })
    switch (url.pathname) {
      case '/api/agent/providers':
        return Response.json({ providers, activeProviderId: 'deepseek' })
      case '/api/agent/capability':
        return Response.json(capability)
      case '/api/agent/active-provider':
        return Response.json({ activeProviderId: (body as { providerId: string }).providerId })
      case '/api/agent/usage/daily':
        return Response.json({ groupBy: 'day', from: '2026-11-01', to: '2026-11-19', buckets: [], totals: { calls: 0, promptTokens: 0, completionTokens: 0, totalTokens: 0, cost: 0, costCurrency: null, partial: false } })
      case '/api/agent/usage/by-model':
        return Response.json({ groupBy: 'model', from: '2026-11-01', to: '2026-11-19', buckets: [], totals: { calls: 0, promptTokens: 0, completionTokens: 0, totalTokens: 0, cost: 0, costCurrency: null, partial: false } })
      default:
        return new Response('', { status: 204 })
    }
  }))
})

afterEach(() => vi.unstubAllGlobals())

describe('AgentProviderSettings 切换建议', () => {
  it('点名当前默认服务商缺密钥，并能直接设为另一个', async () => {
    const user = userEvent.setup()
    render(<AgentProviderSettings />)

    const banner = await screen.findByTestId('agent-switch-suggestion')
    expect(banner.textContent).toContain('DeepSeek')
    expect(banner.textContent).toContain('OpenCode Go')

    await user.click(screen.getByRole('button', { name: '设为默认并启用' }))

    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'PUT',
        path: '/api/agent/active-provider',
        body: { providerId: 'opencode-go' },
      }),
    )
  })
})
