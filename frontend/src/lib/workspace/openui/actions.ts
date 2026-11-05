/**
 * OpenUI action bridge 的动作词汇表。
 *
 * 两类动作必须分开（计划 §8.1、A21）：
 * - **本地动作**（`OpenUILocalAction`）：展开提示、改参数、切换示例、输入草稿、
 *   选择选项。只改 `OpenUIInteractiveState`，不发请求、不回调宿主；
 * - **提交动作**（`OpenUISubmitAction`）：只有“提交回答”会产生 `OpenUISubmission`，
 *   由宿主回调交给领域服务。仅“展示”不构成掌握证据。
 *
 * 这里没有 `run`/`tool`/`mutation`/`open`/`fetch` 之类的动作：artifact 不能自带
 * 工具权限，工具白名单与授权仍由宿主（W2）裁决。
 */

export type OpenUIAnswerKind = 'short-answer' | 'choice'

export type OpenUIAnswer =
  | { kind: 'short-answer'; text: string }
  | { kind: 'choice'; optionIndex: number }

export type OpenUILocalAction =
  | { type: 'toggle-hint'; componentId: string }
  | { type: 'set-slider'; componentId: string; value: number }
  | { type: 'select-example'; componentId: string; index: number }
  | { type: 'set-draft'; componentId: string; text: string }
  | { type: 'select-option'; componentId: string; optionIndex: number }

export type OpenUISubmitAction = {
  type: 'submit-answer'
  componentId: string
  answer: OpenUIAnswer
}

export type OpenUIInteraction = OpenUILocalAction | OpenUISubmitAction

/** 提交事实：带上 artifact 身份与 revision，宿主据此判断是否仍然有效。 */
export type OpenUISubmission = {
  artifactId: string
  revision: number
  componentId: string
  answer: OpenUIAnswer
  submittedAt: string
}
