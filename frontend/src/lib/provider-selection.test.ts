import { describe, expect, it } from 'vitest'

import type { AgentCapability, AgentProvider } from '@/lib/api-types'
import {
  activeCredentialUnusable,
  providerUsable,
  suggestProviderSwitch,
} from '@/lib/provider-selection'

/**
 * 这组用例钉住用户实际踩到的形态：OpenCode Go 的密钥已经保存，但默认服务商
 * 仍是 DeepSeek，而 DeepSeek 的 provider 行指向一个已经不存在的密钥文件
 * （`credentialConfigured=true` + `credentialReadable=false`）。
 */

function provider(overrides: Partial<AgentProvider> & Pick<AgentProvider, 'providerId' | 'name'>): AgentProvider {
  return {
    kind: 'api_key',
    protocol: 'openai',
    baseUrl: 'https://example.invalid/v1',
    models: [],
    currentModelId: null,
    credentialMasked: null,
    credentialConfigured: false,
    createdAt: '2026-11-19T00:00:00Z',
    updatedAt: '2026-11-19T00:00:00Z',
    ...overrides,
  } as AgentProvider
}

const deepseek = provider({
  providerId: 'deepseek',
  name: 'DeepSeek',
  credentialConfigured: true,
  credentialReadable: false,
  authStatus: 'credential_unreadable',
})

const opencodeGo = provider({
  providerId: 'opencode-go',
  name: 'OpenCode Go',
  credentialConfigured: true,
  credentialReadable: true,
  authStatus: 'ready',
})

const brokenCapability: AgentCapability = {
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

describe('providerUsable', () => {
  it('只认可读密钥或免密就绪，不认「有一行配置」', () => {
    expect(providerUsable(opencodeGo)).toBe(true)
    expect(providerUsable(deepseek)).toBe(false)
    expect(providerUsable(provider({ providerId: 'local', name: '本地', authStatus: 'ready_keyless_local' }))).toBe(true)
  })
})

describe('activeCredentialUnusable', () => {
  it('后端 reason 与 credentialReadable=false 都算不可用', () => {
    expect(activeCredentialUnusable(brokenCapability)).toBe(true)
    expect(activeCredentialUnusable({ ...brokenCapability, reason: null, authStatus: 'ready', credentialReadable: true })).toBe(false)
    expect(activeCredentialUnusable(null)).toBe(false)
  })
})

describe('suggestProviderSwitch', () => {
  it('点名缺凭据的默认服务商，并给出已配好的候选', () => {
    const suggestion = suggestProviderSwitch(brokenCapability, [deepseek, opencodeGo])
    expect(suggestion?.activeName).toBe('DeepSeek')
    expect(suggestion?.candidate.providerId).toBe('opencode-go')
  })

  it('没有可用候选时不造一个点了也没用的按钮', () => {
    expect(suggestProviderSwitch(brokenCapability, [deepseek])).toBeNull()
  })

  it('默认服务商本身可用时不给建议', () => {
    const ready: AgentCapability = {
      ...brokenCapability,
      reason: null,
      authStatus: 'ready',
      credentialReadable: true,
      activeProviderId: 'opencode-go',
    }
    expect(suggestProviderSwitch(ready, [deepseek, opencodeGo])).toBeNull()
  })

  it('从未选择过服务商时，名字回落到一句可读的话而不是 id', () => {
    const suggestion = suggestProviderSwitch(
      { ...brokenCapability, activeProviderId: null },
      [opencodeGo],
    )
    expect(suggestion?.activeName).toBe('当前默认服务商')
  })
})
