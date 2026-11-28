import { describe, expect, it } from 'vitest'

import { VENDOR_GROUP_ORDER, VENDOR_PRESETS } from './vendor-presets'

/**
 * 预设里的模型 id 是**推荐候选**，会被逐个渲染成可点按钮（#170）。
 * 脏项在界面上只会表现为一个来路不明的短按钮（issue #170 截图里的 `hu`），
 * 因此这里对数据本身立规：允许的字符、首尾空白、单条内重复，全部钉住。
 */

// 厂商真实 id 的形态：厂商前缀、版本号、量化标签，`:9b` 与 `org/model` 都合法。
const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:@/-]*$/

describe('vendor presets: recommended model ids', () => {
  it.each(VENDOR_PRESETS.map((preset) => [preset.id, preset] as const))(
    '%s lists clean, unique recommended model ids',
    (_id, preset) => {
      expect(preset.recommendedModels.length).toBeGreaterThan(0)
      for (const modelId of preset.recommendedModels) {
        // 首尾空白会渲染成一个看似「空格」的按钮，且保存后与真实 id 不等。
        expect(modelId).toBe(modelId.trim())
        expect(modelId).not.toBe('')
        expect(modelId).not.toMatch(/\s/)
        expect(modelId).toMatch(MODEL_ID)
        // 单条 id 至少是「名字 + 一个字符」，用来挡住 `hu` 这类残片。
        expect(modelId.length).toBeGreaterThanOrEqual(3)
      }
      expect(new Set(preset.recommendedModels).size).toBe(preset.recommendedModels.length)
    },
  )

  it('keeps every preset in a known catalog group', () => {
    for (const preset of VENDOR_PRESETS) {
      expect(VENDOR_GROUP_ORDER).toContain(preset.group)
    }
    expect(new Set(VENDOR_PRESETS.map((preset) => preset.id)).size).toBe(VENDOR_PRESETS.length)
  })
})
