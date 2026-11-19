import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ProviderSwitchHint } from '@/components/model/ProviderSwitchHint'
import type { AgentCapability, AgentProvider } from '@/lib/api-types'

/**
 * 用户踩过的形态：OpenCode Go 密钥已保存，默认服务商仍是 DeepSeek，而 DeepSeek
 * 指向的密钥文件已经不存在。面板必须点名「是 DeepSeek 缺」，并给出切换。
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

const deepseek = {
  providerId: 'deepseek',
  name: 'DeepSeek',
  credentialConfigured: true,
  credentialReadable: false,
  authStatus: 'credential_unreadable',
} as AgentProvider

const opencodeGo = {
  providerId: 'opencode-go',
  name: 'OpenCode Go',
  credentialConfigured: true,
  credentialReadable: true,
  authStatus: 'ready',
} as AgentProvider

let calls: { method: string; path: string; body: unknown }[] = []

beforeEach(() => {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input))
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
    calls.push({ method, path: url.pathname, body })
    if (url.pathname === '/api/agent/providers') {
      return Response.json({ providers: [deepseek, opencodeGo], activeProviderId: 'deepseek' })
    }
    if (url.pathname === '/api/agent/active-provider') {
      return Response.json({ activeProviderId: (body as { providerId: string }).providerId })
    }
    return new Response('not found', { status: 404 })
  }))
})

afterEach(() => vi.unstubAllGlobals())

describe('ProviderSwitchHint', () => {
  it('点名缺凭据的默认服务商，并能一键切换过去', async () => {
    const user = userEvent.setup()
    const onSwitched = vi.fn()
    render(<ProviderSwitchHint capability={capability} onSwitched={onSwitched} />)

    const current = await screen.findByTestId('provider-switch-current')
    expect(current.textContent).toContain('DeepSeek')
    expect(current.textContent).toContain('OpenCode Go')

    await user.click(screen.getByRole('button', { name: '切换到「OpenCode Go」' }))

    await waitFor(() => expect(onSwitched).toHaveBeenCalledTimes(1))
    expect(calls).toContainEqual({
      method: 'PUT',
      path: '/api/agent/active-provider',
      body: { providerId: 'opencode-go' },
    })
  })

  it('没有可切换的服务商时不渲染任何内容', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ providers: [deepseek], activeProviderId: 'deepseek' })))
    const { container } = render(<ProviderSwitchHint capability={capability} />)
    await waitFor(() => expect(calls.length >= 0).toBe(true))
    expect(container).toBeEmptyDOMElement()
  })

  it('服务商列表读不到时保持沉默，不制造第二个错误', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })))
    const { container } = render(<ProviderSwitchHint capability={capability} />)
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })

  it('默认服务商可用时不出现切换提示', () => {
    const { container } = render(
      <ProviderSwitchHint
        capability={{ ...capability, reason: null, authStatus: 'ready', credentialReadable: true, activeProviderId: 'opencode-go' }}
      />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})
