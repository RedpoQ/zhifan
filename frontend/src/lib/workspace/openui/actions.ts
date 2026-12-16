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

export type OpenUIAnswer =
  | { kind: 'short-answer'; text: string }
  | {
      kind: 'choice'
      /**
       * 被选中的**渲染下标**（升序、去重）。单个下标用单元素数组表示。
       *
       * 下标只是“渲染出来的第几项”，服务端无法据此判定；它用于观察记录与
       * 未绑定卡片的展示。
       */
      optionIndices: number[]
      /**
       * 被选中选项的**题目 option key**，只在卡片带有已验证选项绑定时携带。
       *
       * 这是领域判定的唯一依据：key 属于题目声明的选项集合，服务端能据此核对
       * 正确答案。自由文本永远不是选项集合里的成员，所以这里没有 text 字段。
       */
      selectedOptionKeys?: string[]
    }

export type OpenUILocalAction =
  | { type: 'toggle-hint'; componentId: string }
  | { type: 'set-slider'; componentId: string; value: number }
  | { type: 'select-example'; componentId: string; index: number }
  | { type: 'set-draft'; componentId: string; text: string }
  /** 单选覆盖、多选切换；由组件绑定的题型决定，不由调用方指定。 */
  | { type: 'select-option'; componentId: string; optionIndex: number }

export type OpenUISubmitAction = {
  type: 'submit-answer'
  componentId: string
  answer: OpenUIAnswer
}

/** 交互事件来自哪张卡片的哪个修订；缺省表示当前视图自己的事件。 */
export type OpenUIInteractionMeta = {
  artifactId?: string
  revision?: number
}

export type OpenUIInteraction = (OpenUILocalAction | OpenUISubmitAction) & OpenUIInteractionMeta

/** 提交事实：带上 artifact 身份与 revision，宿主据此判断是否仍然有效。 */
export type OpenUISubmission = {
  artifactId: string
  revision: number
  componentId: string
  answer: OpenUIAnswer
  submittedAt: string
  hintUsed?: boolean
}
