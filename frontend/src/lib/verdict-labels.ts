/** Shared learner-facing wording for recorded verdicts. */

/** 后端裁决的四档。`unknown` 表示「没有判定」，不是一档判错。 */
export type VerdictCode = 'correct' | 'partial' | 'wrong' | 'unknown'

/** 同一个裁决在四种句式下的说法。 */
export type VerdictWording = {
  /** 列表、结果格里的名词标签：「正确」。 */
  label: string
  /** 作答回执里的一句话：「答对」。 */
  answer: string
  /** 横幅标题，自带「结果：」前缀：「结果：回答正确」。 */
  banner: string
  /** 历史记录里的过去时：「当时评价：正确」。 */
  recorded: string
}

export const VERDICT_WORDING: Record<VerdictCode, VerdictWording> = {
  correct: {
    label: '正确',
    answer: '答对',
    banner: '结果：回答正确',
    recorded: '当时评价：正确',
  },
  partial: {
    label: '部分正确',
    answer: '部分正确',
    banner: '结果：部分正确',
    recorded: '当时评价：部分正确',
  },
  wrong: {
    label: '错误',
    answer: '答错',
    banner: '结果：回答有误',
    recorded: '当时评价：错误',
  },
  unknown: {
    label: '无法判定',
    answer: '未判定',
    banner: '结果：暂未明确判定',
    recorded: '未评价',
  },
}

/** 词表不认识的后端代码：说「未识别」，不显示代码本身。 */
export const UNRECOGNIZED_VERDICT: VerdictWording = {
  label: '未识别',
  answer: '未识别',
  banner: '结果：未识别',
  recorded: '当时评价：未识别',
}

export function isVerdictCode(value: string): value is VerdictCode {
  return Object.hasOwn(VERDICT_WORDING, value)
}

/** 任意后端代码 → 措辞；不认识的代码用 {@link UNRECOGNIZED_VERDICT}。 */
export function verdictWordingOf(value: string): VerdictWording {
  return isVerdictCode(value) ? VERDICT_WORDING[value] : UNRECOGNIZED_VERDICT
}

export function verdictLabel(value: string): string {
  return verdictWordingOf(value).label
}

/**
 * 后端**真的判过**的三档；返回 `null` 表示「没有判定」。
 *
 * `unknown` 不是第四档判定，而是服务端明确说「这次没有判定」（没有冻结标准、
 * 开放讨论题等）。调用方据此显示判定依据，而不是给学习者一个看起来像结论的
 * 「未判定」。
 */
export function judgedVerdictAnswer(value: string): string | null {
  if (value === 'correct' || value === 'partial' || value === 'wrong') {
    return VERDICT_WORDING[value].answer
  }
  return null
}
