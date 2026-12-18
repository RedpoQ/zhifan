/**
 * 「没有可用模型」的唯一文案所有者。
 *
 * 为什么单独一个模块：配置缺失不是「模型出错了」。同一个事实今天会出现在
 * 学习工作台（出题失败）、回忆页（`?mode=ai`）、Agent 面板三处，之前每处各写
 * 一句，措辞和动作都不一致（有的让人去加 Key，有的让人去选 provider）。
 * 这里只放**机器可读的 reason** → 一句可执行的话 + 一个入口；码值在
 * `lib/api-errors.ts`，页面/组件不得自己再写一份。
 *
 * 文案规则：
 * - 说「还没有配置 / 还没有选择」，不说「模型出错了」；
 * - 每个 reason 的动作必须是用户真的能做的那一步（`no_runtime` 没有可完成的
 *   配置流程，所以不给按钮）；
 * - 不出现实现词（运行时、装配、profile）——用户改不了它们。
 */

import type { AgentCapabilityReason } from '@/lib/api-types'

export type ModelUnavailableReason =
  AgentCapabilityReason
  | 'credential_unreadable'
  | 'runtime_loading'
  | 'ai_disabled'
  | 'unknown'

/** 设置页里「AI 与模型」分区的深链 tab id（`/settings?tab=…`）。 */
export const MODEL_GUIDANCE_SETTINGS_TAB = 'settings-learning'

export type ModelGuidance = {
  reason: ModelUnavailableReason
  /** 标题：一行状态，不是错误警报。 */
  title: string
  /** 面板状态标签（更短的一行）。 */
  stateLabel: string
  /** 一句原因 + 下一步要做什么。 */
  detail: string
  /** 可执行动作的措辞；`null` 表示这一步用户做不了。 */
  action: string | null
}

export const MODEL_GUIDANCE: Record<ModelUnavailableReason, ModelGuidance> = {
  // 启动后后台线程在装配 Agent 运行时：这不是「不可用」，只是一次读早了。
  // 文案不能说实现词，也不给动作，因为用户什么也不用做。
  runtime_loading: {
    reason: 'runtime_loading',
    title: '正在准备 AI 对话',
    stateLabel: '准备中',
    detail: '首次启动要先准备好 AI 对话环境，通常几秒内完成；本地笔记、资料与复习不受影响。',
    action: null,
  },
  no_runtime: {
    reason: 'no_runtime',
    title: '教练暂不可用',
    stateLabel: '暂不可用',
    detail: '当前环境未启用教练对话；本地阅读、笔记与复习仍可正常使用。',
    action: null,
  },
  no_profile: {
    reason: 'no_profile',
    title: '还没有可用的模型',
    stateLabel: '模型未配置',
    detail: '出题、AI 任务与资料问答都需要先配置一个模型提供商；配置后即可使用，在此之前本地阅读、笔记与复习不受影响。',
    action: '去设置配置模型',
  },
  no_active_provider: {
    reason: 'no_active_provider',
    title: '还没有选择 Agent 使用的提供商',
    stateLabel: '未选择提供商',
    detail: '已保存多个提供商时不会自动替你选一个；请先在设置里指定要使用哪一个。选定前本地阅读、笔记与复习仍可正常使用。',
    action: '去设置选择',
  },
  no_credential: {
    reason: 'no_credential',
    title: '选中的提供商缺少可用的 API Key',
    // 状态标签只说用户缺的那一样东西（API Key），不用「凭证」这类内部词：
    // 用户要判断的是「我是不是少填了 Key」，而这个判断得能做得出来。
    stateLabel: '缺少 API Key',
    detail: '这个提供商需要 API Key，但本地还没有可用的 Key；为它填写后即可使用，在此之前不会发起任何模型请求。本地阅读、笔记与复习不受影响。',
    action: '去设置填 API Key',
  },
  credential_unreadable: {
    reason: 'credential_unreadable',
    title: '本机保存的 API Key 无法读取',
    stateLabel: 'API Key 无法读取',
    detail: '本机保存的 API Key 无法读取（可能已损坏或缺失）；请到设置里重新填写并保存这个提供商的 API Key。在此之前不会发起任何模型请求，本地阅读、笔记与复习不受影响。',
    action: '去设置重新填写 API Key',
  },
  ai_disabled: {
    reason: 'ai_disabled',
    title: '远程模型已被关闭',
    stateLabel: '远程模型已关闭',
    detail: '在设置里开启远程模型后即可使用；不依赖模型的功能不受影响。',
    action: '去设置开启',
  },
  unknown: {
    reason: 'unknown',
    title: '还没有可用的模型',
    stateLabel: '模型未配置',
    detail: '出题、AI 任务与资料问答都需要先配置模型；配置后即可使用。',
    action: '去设置配置模型',
  },
}

const KNOWN_REASONS = new Set<string>(Object.keys(MODEL_GUIDANCE))

/** 未知/缺失的 reason 一律归到 `unknown`，不把服务端原样透传给用户。 */
export function normalizeModelReason(value: unknown): ModelUnavailableReason {
  return typeof value === 'string' && KNOWN_REASONS.has(value)
    ? (value as ModelUnavailableReason)
    : 'unknown'
}

export function modelGuidance(value: unknown, forExplanation = false): ModelGuidance {
  const guidance = MODEL_GUIDANCE[normalizeModelReason(value)]
  if (!forExplanation) return guidance
  return {
    ...guidance,
    detail: guidance.reason === 'no_profile'
      ? '讲解需要模型。请在设置的「AI 与模型」中添加模型提供商。'
      : `讲解需要模型。${guidance.detail}`,
  }
}
