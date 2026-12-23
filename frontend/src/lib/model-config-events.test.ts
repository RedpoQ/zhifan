import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { deleteAgentProvider, setAgentActiveProvider, updateAgentProvider } from './api'
import { updateDesktopConfig, updateLLMConfig } from './desktop-config-api'
import { subscribeModelConfigChanged } from './model-config-events'

describe('设置变更通知', () => {
  let events = 0
  let unsubscribe: (() => void) | null = null

  beforeEach(() => {
    events = 0
    unsubscribe = subscribeModelConfigChanged(() => {
      events += 1
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 200 })),
    )
  })

  afterEach(() => {
    unsubscribe?.()
    unsubscribe = null
    vi.unstubAllGlobals()
  })

  it('服务商与桌面模型配置保存成功后发出变更通知', async () => {
    await setAgentActiveProvider('deepseek')
    await updateAgentProvider('deepseek', {
      name: 'DeepSeek',
      kind: 'api_key',
      protocol: 'openai-compatible',
      baseUrl: 'https://api.deepseek.com/v1',
      authMode: 'api_key',
      models: [{ id: 'deepseek-chat' }],
      currentModelId: 'deepseek-chat',
    })
    await deleteAgentProvider('deepseek')
    await updateLLMConfig({ provider: 'deepseek', api_key: 'sk-test' })
    await updateDesktopConfig({
      llm: {
        provider: 'deepseek',
        base_url: 'https://api.deepseek.com/v1',
        model: 'deepseek-chat',
        enabled: true,
      },
      backend_port: 8010,
    })

    expect(events).toBe(5)
  })

  it('保存失败不发变更通知', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{"detail":"bad"}', { status: 500 })),
    )

    await expect(updateLLMConfig({ provider: 'deepseek' })).rejects.toThrow()
    await expect(setAgentActiveProvider('deepseek')).rejects.toThrow()
    expect(events).toBe(0)
  })
})
