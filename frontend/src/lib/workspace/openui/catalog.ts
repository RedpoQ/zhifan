/**
 * 自研 OpenUI catalog（v2）。
 *
 * 重要边界：
 * - 这**不是** OpenUI Lang 的子集，也不假装兼容它。W0 2026-11-05 决策是“先自研
 *   catalog 与 artifact 契约”，等官方 renderer 接入时用 adapter 转换；那时改的是
 *   转换层，不改本文件的组件语义。
 * - catalog 是**白名单**：模型只能请求这里声明的组件与属性，没有“任意脚本”“任意
 *   HTML”“任意工具调用”这类属性。
 * - `capability` 决定交互性质：`display` 只展示；`local` 只改本地状态（零请求）；
 *   `submit` 才会经宿主回调产生领域写入。
 * - v2 只**新增**组件与可选属性，v1 文档因此仍是 v2 的合法子集：旧 artifact
 *   （catalogVersion 1）继续按同一份白名单校验与渲染（`SUPPORTED_CATALOG_VERSIONS`）。
 * - 图形类组件（`diagram` / `plot` / `codeTrace`）只接收**结构化数据**：后端不生成、
 *   不解析 SVG，前端用 JSX 画 SVG；属性里没有 svg/html/script 字符串。
 */

export const OPENUI_CATALOG_VERSION = 2

/** 仍可解码/渲染的目录版本。v1 是 v2 的严格子集，不需要第二套校验器。 */
export const SUPPORTED_CATALOG_VERSIONS: readonly number[] = [1, 2]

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
  | 'diagram'
  | 'codeTrace'
  | 'plot'
  | 'stepCard'
  | 'microBlank'

/** 随后端提示词发布的组件清单。仅由前端提供的组件也在下方 catalog 中注册。 */
// 这两个清单没有 TypeScript 导入方，仍不是死代码：
// `backend/tests/test_openui_catalog_consistency.py` 以正则读取本文件，把它们与
// 后端提示词里的 v2 组件表逐项比对。删除它们会让一致性契约消失（PR #308 的教训）。
export const OPENUI_COMPONENT_NAMES: readonly OpenUIComponentName[] = [
  'markdown',
  'steps',
  'comparison',
  'slider',
  'hint',
  'shortAnswer',
  'choice',
  'result',
  'diagram',
  'codeTrace',
  'plot',
]

/** v2 新增的组件：旧模型/旧提示词没有它们，渲染层不得假设一定存在。 */
export const OPENUI_V2_COMPONENT_NAMES: readonly OpenUIComponentName[] = [
  'diagram',
  'codeTrace',
  'plot',
]

export type OpenUIComponentCapability = 'display' | 'local' | 'submit'

/** 记录数组里单个字段的规格（`records` 用）。 */
export type OpenUIRecordFieldSpec =
  | { kind: 'text'; required: boolean; maxLength: number }
  | { kind: 'number'; required: boolean; min: number; max: number; integer?: boolean }

export type OpenUIPropSpec =
  | { kind: 'text'; required: boolean; maxLength: number }
  | { kind: 'number'; required: boolean; min: number; max: number; integer?: boolean }
  | { kind: 'enum'; required: boolean; values: readonly string[] }
  | { kind: 'textList'; required: boolean; minItems: number; maxItems: number; maxLength: number }
  | { kind: 'pairs'; required: boolean; minItems: number; maxItems: number; maxLength: number }
  | { kind: 'examples'; required: boolean; maxItems: number; maxLength: number }
  | {
      kind: 'records'
      required: boolean
      minItems: number
      maxItems: number
      fields: Record<string, OpenUIRecordFieldSpec>
    }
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
const enumProp = (values: readonly string[]): OpenUIPropSpec => ({
  kind: 'enum',
  required: false,
  values,
})
const records = (
  minItems: number,
  maxItems: number,
  fields: Record<string, OpenUIRecordFieldSpec>,
  required = true,
): OpenUIPropSpec => ({ kind: 'records', required, minItems, maxItems, fields })
const recordText = (maxLength: number, required = true): OpenUIRecordFieldSpec => ({
  kind: 'text',
  required,
  maxLength,
})
const recordNumber = (min: number, max: number, required = true, integer = false): OpenUIRecordFieldSpec => ({
  kind: 'number',
  required,
  min,
  max,
  integer,
})

/**
 * 每个组件的属性都在这里声明，`validate.ts`
 * 只按声明校验，渲染层只读取已规范化的属性。
 *
 * `bindSliderId` 是 v2 的联动入口：值必须是**同一张卡片里** `slider` 组件的 id；
 * 它只改变“当前展示哪一个值/哪一步”，不产生提交，也不写库。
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
  stepCard: {
    name: 'stepCard',
    label: '步进卡片',
    capability: 'local',
    props: { title: text(200, false), steps: textList(1, 12, 800) },
  },
  microBlank: {
    name: 'microBlank',
    label: '微填空',
    capability: 'local',
    props: { prompt: text(220), answers: textList(1, 6, 40) },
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
  diagram: {
    name: 'diagram',
    label: '结构图',
    capability: 'display',
    props: {
      title: text(200, false),
      /** `flow` 按层展开；`tree` 同层排布（很小，够用即可，不引入布局库）。 */
      layout: enumProp(['flow', 'tree']),
      nodes: records(2, 12, {
        id: recordText(32),
        label: recordText(80),
        group: recordText(24, false),
      }),
      edges: records(
        0,
        24,
        {
          from: recordText(32),
          to: recordText(32),
          label: recordText(40, false),
        },
        // 只有节点、没有边也是合法图（孤立概念），不强制模型编一条边。
        false,
      ),
    },
  },
  codeTrace: {
    name: 'codeTrace',
    label: '代码轨迹',
    capability: 'display',
    props: {
      title: text(200, false),
      language: text(24, false),
      code: text(2000),
      steps: records(1, 12, {
        /** 1 起的代码行号；越界步骤在文档级清洗时丢弃并告警。 */
        line: recordNumber(1, 400, true, true),
        note: recordText(300),
      }),
      bindSliderId: text(64, false),
    },
  },
  plot: {
    name: 'plot',
    label: '曲线 / 信号',
    capability: 'display',
    props: {
      title: text(200, false),
      xLabel: text(60, false),
      yLabel: text(60, false),
      xMin: number(-1_000_000, 1_000_000),
      xMax: number(-1_000_000, 1_000_000),
      yMin: number(-1_000_000, 1_000_000),
      yMax: number(-1_000_000, 1_000_000),
      seriesLabel: text(60, false),
      /** 单序列最小实现：波形就是 x 为时间的退化情形，不另开组件。 */
      points: records(1, 120, {
        x: recordNumber(-1_000_000, 1_000_000),
        y: recordNumber(-1_000_000, 1_000_000),
      }),
      bindSliderId: text(64, false),
    },
  },
}

/** 引用同一张卡片里 `slider` 组件的属性名（v2 联动值入口）。 */
export const OPENUI_BIND_SLIDER_PROP = 'bindSliderId' as const

export const OPENUI_RESULT_STATUSES = ['correct', 'partial', 'wrong', 'unknown'] as const
export type OpenUIResultStatus = (typeof OPENUI_RESULT_STATUSES)[number]

export function isCatalogComponent(value: unknown): value is OpenUIComponentName {
  return typeof value === 'string' && Object.hasOwn(OPENUI_CATALOG, value)
}

export function catalogSpec(name: OpenUIComponentName): OpenUIComponentSpec {
  return OPENUI_CATALOG[name]
}
