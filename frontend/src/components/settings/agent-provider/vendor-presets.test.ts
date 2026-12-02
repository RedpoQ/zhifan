import { describe, expect, it } from 'vitest'

import { VENDOR_GROUP_ORDER, VENDOR_PRESETS } from './vendor-presets'

/**
 * 预设里的模型 id 是**推荐候选**，会被逐个渲染成可点按钮（#170）。
 * 脏项在界面上只会表现为一个来路不明的短按钮（issue #170 截图里的 `hu`），
 * 因此这里对数据本身立规：允许的字符、首尾空白、单条内重复，全部钉住。
 *
 * 另一条更贵的规则：**没核对过的 id 不许进预设**。用户按预设保存后第一次对话
 * 就是 404，而他看到的是自己刚配好的服务商（#75/#153）。核对过的只有 DeepSeek
 * 的两个官方 id；真实候选由「测试连接并获取模型」按 `/models` 返回。
 */

// 厂商真实 id 的形态：厂商前缀、版本号、量化标签，`:9b` 与 `org/model` 都合法。
const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:@/-]*$/

/** 唯一允许出现在预设里的模型 id，按预设 id 分组（每条都要有核对来源）。 */
const VERIFIED_RECOMMENDATIONS: Readonly<Record<string, readonly string[]>> = {
  deepseek: ['deepseek-chat', 'deepseek-reasoner'],
}

describe('vendor presets: recommended model ids', () => {
  it.each(VENDOR_PRESETS.map((preset) => [preset.id, preset] as const))(
    '%s only recommends ids that were verified against the provider',
    (id, preset) => {
      expect([...(preset.recommendedModels ?? [])]).toEqual([
        ...(VERIFIED_RECOMMENDATIONS[id] ?? []),
      ])
    },
  )

  it.each(
    VENDOR_PRESETS.flatMap((preset) =>
      (preset.recommendedModels ?? []).map((modelId) => [preset.id, modelId] as const),
    ),
  )('%s recommends a clean model id: %s', (_id, modelId) => {
    // 首尾空白会渲染成一个看似「空格」的按钮，且保存后与真实 id 不等。
    expect(modelId).toBe(modelId.trim())
    expect(modelId).not.toMatch(/\s/)
    expect(modelId).toMatch(MODEL_ID)
    // 单条 id 至少是「名字 + 一个字符」，用来挡住 `hu` 这类残片。
    expect(modelId.length).toBeGreaterThanOrEqual(3)
  })

  it('does not repeat a model id inside one preset', () => {
    for (const preset of VENDOR_PRESETS) {
      const ids = preset.recommendedModels ?? []
      expect(new Set(ids).size).toBe(ids.length)
    }
  })

  it('keeps every preset in a known catalog group', () => {
    for (const preset of VENDOR_PRESETS) {
      expect(VENDOR_GROUP_ORDER).toContain(preset.group)
    }
    expect(new Set(VENDOR_PRESETS.map((preset) => preset.id)).size).toBe(VENDOR_PRESETS.length)
  })

  it('leaves the catalog without a model list the common case', () => {
    // 只有一家有核对过的 id：预设表达的是连接参数，不是模型清单。
    const withModels = VENDOR_PRESETS.filter((preset) => (preset.recommendedModels ?? []).length > 0)
    expect(withModels.map((preset) => preset.id)).toEqual(['deepseek'])
  })
})
