import { describe, expect, it } from 'vitest'

import { parseModelsJson } from './models-json-import'

describe('parseModelsJson', () => {
  it('reads pi providers into independent drafts and maps api protocols', () => {
    const result = parseModelsJson(
      JSON.stringify({
        providers: {
          deepseek: {
            apiKey: 'sk-fake-not-a-real-key',
            baseUrl: 'https://api.deepseek.com/v1',
            api: 'openai-completions',
            models: [
              'deepseek-chat',
              { id: 'deepseek-reasoner', name: 'Reasoner', maxTokens: 64000 },
            ],
          },
          gateway: {
            baseUrl: 'http://127.0.0.1:11434/v1',
            api: 'dsh',
            models: ['local-model'],
          },
        },
      }),
    )

    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.entries.map((entry) => entry.name)).toEqual(['deepseek', 'gateway'])

    const [deepseek, gateway] = result.entries
    expect(deepseek?.draft).toMatchObject({
      name: 'deepseek',
      baseUrl: 'https://api.deepseek.com/v1',
      protocol: 'openai-compatible',
      hasApiKey: true,
      models: [
        { id: 'deepseek-chat' },
        { id: 'deepseek-reasoner', name: 'Reasoner', maxTokens: 64000 },
      ],
    })
    expect(gateway?.draft).toMatchObject({
      protocol: 'dsh-adapter',
      hasApiKey: false,
      models: [{ id: 'local-model' }],
    })
  })

  it('keeps one provider problem from hiding its siblings', () => {
    const result = parseModelsJson(
      JSON.stringify({
        providers: {
          good: { baseUrl: 'https://good.example/v1', models: ['a'] },
          noBaseUrl: { models: ['b'] },
          badApi: { baseUrl: 'https://bad.example/v1', api: 'anthropic-messages', models: ['c'] },
          noModels: { baseUrl: 'https://empty.example/v1', models: [] },
          notAnObject: 'nope',
        },
      }),
    )

    expect(result.ok).toBe(true)
    if (!result.ok) return
    const byName = Object.fromEntries(result.entries.map((entry) => [entry.name, entry]))
    expect(byName.good?.draft?.models).toEqual([{ id: 'a' }])
    expect(byName.noBaseUrl?.problem).toContain('baseUrl')
    expect(byName.badApi?.problem).toContain('anthropic-messages')
    expect(byName.noModels?.problem).toContain('models')
    expect(byName.notAnObject?.problem).toContain('不是对象')
  })

  it('rejects a file that is not the pi shape instead of importing nothing silently', () => {
    expect(parseModelsJson('not json')).toEqual({
      ok: false,
      error: 'JSON 无法解析，请检查是否复制完整',
    })
    expect(parseModelsJson('{"models": []}')).toEqual({
      ok: false,
      error: '没有找到 providers 字段（需要 pi 的 models.json 结构）',
    })
    expect(parseModelsJson('{"providers": {}}')).toEqual({
      ok: false,
      error: 'providers 是空的，没有可导入的内容',
    })
  })

  it('ignores unusable maxTokens instead of copying a negative number', () => {
    const result = parseModelsJson(
      JSON.stringify({
        providers: {
          p: {
            baseUrl: 'https://p.example/v1',
            models: [{ id: 'm', maxTokens: -1 }, { id: 'n', maxTokens: 0 }],
          },
        },
      }),
    )
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.entries[0]?.draft?.models).toEqual([{ id: 'm' }, { id: 'n' }])
  })
})
