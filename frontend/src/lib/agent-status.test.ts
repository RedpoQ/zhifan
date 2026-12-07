import { readFileSync } from 'node:fs'
import path from 'node:path'

import { describe, expect, it } from 'vitest'

import type { AgentCapability } from '@/lib/api-types'
import { modelGuidance } from '@/lib/model-guidance'
import {
  AGENT_READINESS_RULES,
  agentBlockedGuidance,
  agentBlockedReason,
  agentCredentialFacts,
  agentReadiness,
  isAgentSendable,
  type AgentBlockerStatus,
} from '@/lib/agent-status'

/** 服务端报的默认「全部就绪」事实；每个用例只改它关心的那一位。 */
function capability(overrides: Partial<AgentCapability> = {}): AgentCapability {
  return {
    runtime_ready: true,
    profile_ready: true,
    credential_configured: true,
    reason: null,
    ...overrides,
  }
}

/** 旧服务端：不带 `reason`，也不带任何凭证字段。 */
function legacyCapability(overrides: Record<string, unknown> = {}): AgentCapability {
  return { runtime_ready: true, profile_ready: true, ...overrides } as unknown as AgentCapability
}

describe('Agent 就绪判定', () => {
  it('follows the server reason even when a boolean fact reads the opposite way', () => {
    // 凭证文件丢了：`credential_configured` 是行的原始事实，`reason` 才是
    // 「这次运行起不来」的答案。客户端自己按布尔重算就会把这个人放进输入框。
    const ready = agentReadiness(capability({ reason: 'no_credential', credential_configured: true }))
    expect(ready).toEqual({ status: 'no-credential' })
    expect(isAgentSendable(ready)).toBe(false)

    // 同理：服务端已经判定不能跑时，`runtime_ready`/`profile_ready` 说什么都不改结论。
    expect(agentReadiness(capability({ reason: 'no_runtime', runtime_ready: true }))).toEqual({
      status: 'no-runtime',
    })
  })

  it('keeps the server order for the four blockers', () => {
    expect(agentReadiness(capability({ reason: 'no_runtime' }))).toEqual({ status: 'no-runtime' })
    expect(agentReadiness(capability({ reason: 'no_profile' }))).toEqual({ status: 'no-profile' })
    expect(agentReadiness(capability({ reason: 'no_active_provider' }))).toEqual({
      status: 'no-active-provider',
    })
    expect(agentReadiness(capability({ reason: 'no_credential' }))).toEqual({
      status: 'no-credential',
    })
  })

  it('treats an assembling runtime as "read again later", not as a blocker to explain', () => {
    // 装配中的 reason 就是 no_runtime；但这一次读早了，不能说「配了也没用」。
    const readiness = agentReadiness(
      capability({ runtime_state: 'assembling', runtime_ready: false, reason: 'no_runtime' }),
    )
    expect(readiness).toEqual({ status: 'runtime-loading' })
    expect(isAgentSendable(readiness)).toBe(false)
  })

  it('derives the same verdict from booleans when the server sends no reason', () => {
    expect(agentReadiness(legacyCapability({ runtime_ready: false }))).toEqual({
      status: 'no-runtime',
    })
    expect(agentReadiness(legacyCapability({ profile_ready: false }))).toEqual({
      status: 'no-profile',
    })
    expect(agentReadiness(legacyCapability({ selectionReady: false }))).toEqual({
      status: 'no-active-provider',
    })
    expect(agentReadiness(legacyCapability({ credential_configured: false }))).toEqual({
      status: 'no-credential',
    })
    // 三个事实都报齐的老服务端：仍判可发送。
    expect(agentReadiness(legacyCapability({ credential_configured: true }))).toEqual({
      status: 'ready',
    })
    // 凭证事实一个字都没报、也没有回落读法：按「不能发」处理，不猜。
    expect(agentReadiness(legacyCapability())).toEqual({ status: 'no-credential' })
  })

  it('uses the legacy credential reading only when the capability omits it', () => {
    const noCredentialField = legacyCapability()
    expect(agentReadiness(noCredentialField, { credentialFallback: true })).toEqual({
      status: 'ready',
    })
    // 服务端明确说没凭证时，另一份读法不能把它改回来。
    expect(
      agentReadiness(capability({ credential_configured: false }), { credentialFallback: true }),
    ).toEqual({ status: 'no-credential' })
  })

  it('falls back to the boolean facts for a reason it does not know', () => {
    // 比本客户端新的服务端加了 reason 值：回落布尔事实，不猜「能跑」。
    const readiness = agentReadiness(
      legacyCapability({ reason: 'no_such_reason', credential_configured: true }),
    )
    expect(readiness).toEqual({ status: 'ready' })
    expect(
      agentReadiness(legacyCapability({ reason: 'no_such_reason', runtime_ready: false })),
    ).toEqual({ status: 'no-runtime' })
  })

  it('takes the copy from the single guidance owner', () => {
    const readiness = agentReadiness(capability({ reason: 'no_active_provider' }))
    expect(agentBlockedGuidance(readiness)).toEqual(modelGuidance('no_active_provider'))
    expect(agentBlockedGuidance(agentReadiness(capability()))).toBeNull()
  })

  it('keeps "can authenticate" and "a credential is stored" apart', () => {
    // 本机免密模型：能认证，但这一行没有存任何凭证。
    const keyless = agentCredentialFacts(
      capability({
        credential_configured: true,
        authStatus: 'ready_keyless_local',
        credentialConfigured: false,
        credentialReadable: false,
        authentication_ready: true,
      }),
    )
    expect(keyless).toEqual({
      authenticationReady: true,
      credentialStored: false,
      credentialReadable: false,
      unreadable: false,
    })

    const unreadable = agentCredentialFacts(
      capability({
        reason: 'no_credential',
        credential_configured: false,
        authStatus: 'credential_unreadable',
        credentialConfigured: true,
        credentialReadable: false,
        authentication_ready: false,
      }),
    )
    expect(unreadable.unreadable).toBe(true)
    expect(unreadable.credentialStored).toBe(true)
    expect(unreadable.authenticationReady).toBe(false)
  })
})

/** 去掉注释：门禁要查的是**代码**里还有没有第二份顺序。 */
function stripComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|\s)\/\/[^\n]*/g, '$1')
}

/**
 * D-30：判定顺序、服务端 reason 码与 blocker 只在 `AGENT_READINESS_RULES` 里写一次。
 *
 * 这三条是一组门禁：把顺序再抄一份回 `agentReadiness`（旧实现就是这么回退的），
 * 第三条立刻红；把映射写成第二份字面量，第二条红；挪动表里的顺序，第一条红。
 */
describe('就绪判定的单一所有者', () => {
  const ORDER: AgentBlockerStatus[] = [
    'no-runtime',
    'no-profile',
    'no-active-provider',
    'no-credential',
  ]

  it('reads the fallback facts in exactly the table order', () => {
    expect(AGENT_READINESS_RULES.map((rule) => rule.blocker)).toEqual(ORDER)

    // 第 i 条起全部不满足时，判定必须停在第 i 条——顺序就是表序。
    ORDER.forEach((blocker, index) => {
      const broken = ORDER.slice(index)
      const legacy = {
        runtime_ready: !broken.includes('no-runtime'),
        profile_ready: !broken.includes('no-profile'),
        selectionReady: !broken.includes('no-active-provider'),
        credential_configured: !broken.includes('no-credential'),
      } as unknown as AgentCapability
      expect(agentReadiness(legacy)).toEqual({ status: blocker })
    })
  })

  it('maps every reason and every blocker through that one table', () => {
    for (const rule of AGENT_READINESS_RULES) {
      // 服务端的 reason 就是那张表的码：结论必须一致，哪怕布尔事实读起来是「就绪」。
      expect(agentReadiness(capability({ reason: rule.reason }))).toEqual({
        status: rule.blocker,
      })
      expect(agentBlockedReason({ status: rule.blocker })).toBe(rule.reason)
    }

    // 装配中不在服务端的四个 reason 里，但同样要有文案；表不完整时不得漏出 unknown。
    expect(agentBlockedReason({ status: 'runtime-loading' })).toBe('runtime_loading')
    expect(agentBlockedReason({ status: 'ready' })).toBeNull()
    for (const blocker of ORDER) {
      const reason = agentBlockedReason({ status: blocker })
      expect(reason).not.toBeNull()
      expect(modelGuidance(reason).title.length).toBeGreaterThan(0)
    }
  })

  it('does not keep a second copy of the order in source', () => {
    const code = stripComments(
      readFileSync(path.resolve(__dirname, 'agent-status.ts'), 'utf-8'),
    )
    const start = code.indexOf('export function agentReadiness')
    const end = code.indexOf('export function isAgentSendable')
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)

    // 判定函数里不许再读布尔事实：那是第二份顺序（D-30 的由来）。
    expect(code.slice(start, end)).not.toMatch(
      /runtime_ready|profile_ready|selectionReady|credential_configured|authentication_ready/,
    )
    // 顺序事实在整份源码里只出现一次，就在那张表里。
    for (const field of ['runtime_ready', 'profile_ready', 'selectionReady']) {
      expect(code.match(new RegExp(`\\b${field}\\b`, 'g')) ?? []).toHaveLength(1)
    }
  })
})
