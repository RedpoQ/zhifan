/**
 * 自研 OpenUI catalog（第一切片）。
 *
 * 重要边界：
 * - 这**不是** OpenUI Lang 的子集，也不假装兼容它。W0 2026-11-05 决策是“先自研
 *   catalog 与 artifact 契约”，等官方 renderer 接入时用 adapter 转换；那时改的是
 *   转换层，不改本文件的组件语义。
 * - catalog 是**白名单**：模型只能请求这里声明的组件与属性，没有“任意脚本”“任意
 *   HTML”“任意工具调用”这类属性。
 * - `capability` 决定交互性质：`display` 只展示；`local` 只改本地状态（零请求）；
 *   `submit` 才会经宿主回调产生领域写入。
 */

export const OPENUI_CATALOG_VERSION = 1

/** 单份 artifact 的组件数量上限（防止病态文档）。 */
export const OPENUI_MAX_COMPONENTS = 32

/** 单个属性文本的硬上限（校验层按组件再收窄）。 */
export const OPENUI_MAX_TEXT_LENGTH = 4000

export type OpenUIComponentName =
  | 'markdown'
  | 'steps'
  | 'comparison'
  | 'slider'
  | 'hint'
  | 'shortAnswer'
  | 'choice'
  | 'result'

export const OPENUI_COMPONENT_NAMES: readonly OpenUIComponentName[] = [
  'markdown',
  'steps',
  'comparison',
  'slider',
  'hint',
  'shortAnswer',
  'choice',
  'result',
]

export type OpenUIComponentCapability = 'display' | 'local' | 'submit'

export type OpenUIPropSpec =
  | { kind: 'text'; required: boolean; maxLength: number }
  | { kind: 'number'; required: boolean; min: number; max: number; integer?: boolean }
  | { kind: 'textList'; required: boolean; minItems: number; maxItems: number; maxLength: number }
  | { kind: 'pairs'; required: boolean; minItems: number; maxItems: number; maxLength: number }
  | { kind: 'examples'; required: boolean; maxItems: number; maxLength: number }
  | { kind: 'status'; required: boolean }

export type OpenUIComponentSpec = {
  name: OpenUIComponentName
  label: string
  capability: OpenUIComponentCapability
  props: Record<string, OpenUIPropSpec>
}

const text = (maxLength: number, required = true): OpenUIPropSpec => ({ kind: 'text', required, maxLength })
const number = (min: number, max: number, required = true, integer = false): OpenUIPropSpec => ({
  kind: 'number',
  required,
  min,
  max,
  integer,
})
const textList = (minItems: number, maxItems: number, maxLength: number): OpenUIPropSpec => ({
  kind: 'textList',
  required: true,
  minItems,
  maxItems,
  maxLength,
})

/**
 * 八个首批组件。每个组件的属性都在这里声明，`validate.ts` 只按声明校验，
 * 渲染层只读取已规范化的属性。
 */
export const OPENUI_CATALOG: Record<OpenUIComponentName, OpenUIComponentSpec> = {
  markdown: {
    name: 'markdown',
    label: '说明',
    capability: 'display',
    props: { text: text(OPENUI_MAX_TEXT_LENGTH) },
  },
  steps: {
    name: 'steps',
    label: '分步解释',
    capability: 'display',
    props: {
      title: text(200, false),
      steps: textList(1, 12, 800),
    },
  },
  comparison: {
    name: 'comparison',
    label: '概念对比',
    capability: 'display',
    props: {
      title: text(200, false),
      leftLabel: text(120),
      rightLabel: text(120),
      rows: { kind: 'pairs', required: true, minItems: 1, maxItems: 12, maxLength: 300 },
    },
  },
  slider: {
    name: 'slider',
    label: '参数演示',
    capability: 'local',
    props: {
      label: text(120),
      min: number(-1_000_000, 1_000_000),
      max: number(-1_000_000, 1_000_000),
      step: number(0.001, 1_000_000),
      value: number(-1_000_000, 1_000_000, false),
      unit: text(16, false),
      examples: { kind: 'examples', required: false, maxItems: 6, maxLength: 60 },
    },
  },
  hint: {
    name: 'hint',
    label: '提示',
    capability: 'local',
    props: {
      summary: text(200),
      body: text(OPENUI_MAX_TEXT_LENGTH),
    },
  },
  shortAnswer: {
    name: 'shortAnswer',
    label: '短答',
    capability: 'submit',
    props: {
      prompt: text(1000),
      placeholder: text(200, false),
      maxLength: number(1, OPENUI_MAX_TEXT_LENGTH, false, true),
      submitLabel: text(60, false),
      hint: text(500, false),
    },
  },
  choice: {
    name: 'choice',
    label: '选择作答',
    capability: 'submit',
    props: {
      prompt: text(1000),
      options: textList(2, 8, 200),
      submitLabel: text(60, false),
      hint: text(500, false),
    },
  },
  result: {
    name: 'result',
    label: '结果反馈',
    capability: 'display',
    props: {
      status: { kind: 'status', required: true },
      title: text(200),
      detail: text(2000, false),
    },
  },
}

export const OPENUI_RESULT_STATUSES = ['correct', 'partial', 'wrong', 'unknown'] as const
export type OpenUIResultStatus = (typeof OPENUI_RESULT_STATUSES)[number]

export function isCatalogComponent(value: unknown): value is OpenUIComponentName {
  return typeof value === 'string' && (OPENUI_COMPONENT_NAMES as readonly string[]).includes(value)
}

export function catalogSpec(name: OpenUIComponentName): OpenUIComponentSpec {
  return OPENUI_CATALOG[name]
}
