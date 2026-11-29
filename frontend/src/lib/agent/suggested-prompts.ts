import type { TeachingMode } from '@/lib/clients/agent'

/**
 * 教练面板的**建议问法**（预设问题）：点了只是把这句话填进输入框。
 *
 * 文案只在这里一份。它回答「我可以怎么问」，不回答「教练该怎么教」——教法由
 * harness 按这句话与当前单元性质决定，不给用户当控件（#174 裁决、DEF-04）。
 * 所以每一项都必须读起来是一句**能直接发出去的话**，不是模式名。
 */
export type SuggestedPrompt = {
  label: string
  prompt: string
}

/** 面板（未绑定线程）里按当前教法给出的问法。 */
const PANEL_PROMPTS: Record<TeachingMode, readonly SuggestedPrompt[]> = {
  guided: [
    { label: '先诊再讲', prompt: '先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。' },
    { label: '查漏补缺', prompt: '结合我最近的学习记录，挑一个最容易混淆的点考考我。' },
  ],
  direct_answer: [
    { label: '核心拆解', prompt: '用清晰的结构和一个具体例子，直接拆解当前的核心概念。' },
    { label: '对比区分', prompt: '对比这部分最容易混淆的两个概念，并列出适用条件。' },
  ],
  independent_practice: [
    { label: '出一道选择题', prompt: '围绕当前资料出一道交互选择题考我，先不要给答案。' },
    { label: '出一道简答题', prompt: '围绕当前要点出一道独立作答练习，我答完后再点评。' },
  ],
}

/** 线程里的问法：教练只谈当前草稿/资料，或出迁移题且不提前泄题。 */
const THREAD_PROMPTS: Record<TeachingMode, readonly SuggestedPrompt[]> = {
  guided: [
    { label: '请看我的草稿', prompt: '请看我当前的作品草稿，指出最关键的表达漏洞或证据边界问题，并告诉我先改哪一处。' },
    { label: '给我看个反例', prompt: '给我看一个具体的反例或边界情况，帮我分辨哪里容易混淆。' },
  ],
  direct_answer: [
    { label: '直接拆解卡点', prompt: '请结合我当前的线程问题和草稿，用步骤和正反边界直接拆解核心机理。' },
    { label: '生成图解对比卡', prompt: '请把当前问题的核心边界整理成一张互动图解卡，包含正反对比、推理步骤和 1 道检验题。' },
  ],
  independent_practice: [
    { label: '让我自己试讲', prompt: '先别给参考解，让我按现在的理解试讲一遍，你帮我听哪一步断了。' },
    { label: '考我一道迁移题', prompt: '保持核心规则不变但换一个新条件考我，先不要提前泄题答案。' },
  ],
}

/** 当前教法 + 是否在线程里的问法列表；只是文本，不含任何行为开关。 */
export function suggestedPrompts(mode: TeachingMode, inThread: boolean): readonly SuggestedPrompt[] {
  const table = inThread ? THREAD_PROMPTS : PANEL_PROMPTS
  return table[mode] ?? []
}
