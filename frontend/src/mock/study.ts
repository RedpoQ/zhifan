import type { CurrentDocumentResponse, SourceResponse } from '@/lib/api-types'

export type MasteryState = 'not_started' | 'learning' | 'partial' | 'mastered'
export type JudgmentResult = 'correct' | 'partial' | 'wrong' | 'unknown'

export type LearningUnit = {
  id: string
  title: string
  summary: string
  keyPoints: string[]
  difficulties: string[]
  sourceRefs: SourceResponse[]
  mastery: MasteryState
  question: {
    type: '回忆题' | '理解题' | '解释题' | '比较题'
    stem: string
    prompt: string
    sampleAnswer: string
    judgment: {
      result: JudgmentResult
      summary: string
      missingPoints: string[]
      errorReason: string
      reviewHint: string
      weaknessRecorded: boolean
    }
  }
}

export type WeaknessItem = {
  id: string
  unitId: string
  unitTitle: string
  question: string
  userAnswer: string
  standardPoints: string[]
  errorReason: string
  sourceRefs: SourceResponse[]
  reviewStatus: '待复习' | '复习中' | '已回看原文'
}

export const fallbackDocument: CurrentDocumentResponse = {
  id: 'demo-document',
  title: '认知负荷与多媒体学习',
  fileName: '认知负荷与多媒体学习.pdf',
  totalPages: 42,
  parsedPages: 42,
  chunkCount: 126,
  status: 'ready',
}

const sourceIntro: SourceResponse = {
  id: 'source-intro',
  documentTitle: fallbackDocument.title,
  page: 6,
  section: '第一章 学习材料的复杂性',
  excerpt: '学习任务的复杂性来自元素之间的相互作用，先验知识越少，学习者感受到的内在负荷越高。',
}

const sourceDesign: SourceResponse = {
  id: 'source-design',
  documentTitle: fallbackDocument.title,
  page: 18,
  section: '第二章 教学设计原则',
  excerpt: '冗余信息、分散注意和不必要的格式切换会增加外在认知负荷，影响学习者将资源投入到真正的理解上。',
}

const sourceTransfer: SourceResponse = {
  id: 'source-transfer',
  documentTitle: fallbackDocument.title,
  page: 27,
  section: '第三章 迁移与复习',
  excerpt: '当学习者需要在新情境中复述概念、比较差异并解释原因时，才能更可靠地判断是否真正掌握。',
}

export const learningUnits: LearningUnit[] = [
  {
    id: 'unit-1',
    title: '学习单元 01 · 内在认知负荷',
    summary: '理解材料本身的复杂性如何决定学习难度，以及为什么它不能靠简化界面直接消除。',
    keyPoints: [
      '内在认知负荷来自知识元素的相互依赖关系。',
      '学习者先验知识越少，同一材料感受到的内在负荷越高。',
      '降低内在负荷的方式是重组学习顺序，而不是删掉核心概念。',
    ],
    difficulties: [
      '容易把“材料难”误解为“界面差”导致的负担。',
      '容易忽略先验知识对同一内容难度判断的影响。',
    ],
    sourceRefs: [sourceIntro, sourceTransfer],
    mastery: 'learning',
    question: {
      type: '理解题',
      stem: '为什么内在认知负荷不能简单通过“少放一点信息”来解决？',
      prompt: '请用 2-4 句话说明原因，并提到学习目标与知识依赖关系。',
      sampleAnswer: '因为内在认知负荷来自概念本身的依赖结构，若直接删减核心信息，会改变学习目标。更合理的做法是拆分顺序、提供脚手架，让学习者逐步处理这些依赖关系。',
      judgment: {
        result: 'partial',
        summary: '你提到了“内容本身难”，但还没有说明为什么不能直接删减核心信息。',
        missingPoints: [
          '缺少“删减核心信息会改变学习目标”的说明。',
          '缺少“应通过拆分顺序或脚手架降低负担”的策略。',
        ],
        errorReason: '当前回答只停留在“材料复杂”，没有把复杂性与学习目标、知识依赖结构联系起来。',
        reviewHint: '复习第一章中“复杂性来自元素交互”的段落，再重新解释“为什么不能直接删掉难点”。',
        weaknessRecorded: true,
      },
    },
  },
  {
    id: 'unit-2',
    title: '学习单元 02 · 外在认知负荷',
    summary: '识别由不良教学设计引入的额外负担，并理解如何通过呈现方式优化学习体验。',
    keyPoints: [
      '外在认知负荷来自与目标无关的干扰信息。',
      '分散注意和冗余表述会占用工作记忆。',
      '良好设计应让注意力集中在核心概念及其关系上。',
    ],
    difficulties: [
      '容易把“内容多”与“设计差”混为一谈。',
    ],
    sourceRefs: [sourceDesign],
    mastery: 'partial',
    question: {
      type: '比较题',
      stem: '请比较内在认知负荷与外在认知负荷的来源差异。',
      prompt: '至少给出一个“来自内容本身”和一个“来自呈现方式”的对比例子。',
      sampleAnswer: '内在认知负荷来自知识本身的复杂结构，例如多个概念必须同时理解。外在认知负荷来自呈现方式，例如同一信息重复出现或图文分离导致来回切换。',
      judgment: {
        result: 'correct',
        summary: '对来源差异的划分清楚，也给出了有效例子。',
        missingPoints: [],
        errorReason: '无明显错误。',
        reviewHint: '可以继续进入下一单元。',
        weaknessRecorded: false,
      },
    },
  },
  {
    id: 'unit-3',
    title: '学习单元 03 · 用提问验证掌握',
    summary: '通过主动回忆、解释和比较来验证是否真正掌握，而不是停留在“看懂了”。',
    keyPoints: [
      '主动提问比被动浏览更容易暴露理解漏洞。',
      '判断掌握需要看能否解释原因、比较概念和迁移应用。',
      '错误答案应沉淀为后续复习入口。',
    ],
    difficulties: [
      '学习者容易把“熟悉感”误认为掌握。',
    ],
    sourceRefs: [sourceTransfer],
    mastery: 'not_started',
    question: {
      type: '解释题',
      stem: '为什么系统要把错误答案记录成未掌握点，而不是只显示一次解析？',
      prompt: '请把回答和“复习闭环”联系起来。',
      sampleAnswer: '因为一次解析只能解释当前错误，未掌握点记录才能把问题带入后续复习，帮助学习者知道下次该重点回看什么。',
      judgment: {
        result: 'unknown',
        summary: '当前尚未作答。',
        missingPoints: ['等待用户输入答案后生成判定结果。'],
        errorReason: '暂无。',
        reviewHint: '开始作答后系统会生成判定。',
        weaknessRecorded: false,
      },
    },
  },
]

export const weaknessItems: WeaknessItem[] = [
  {
    id: 'weakness-1',
    unitId: 'unit-1',
    unitTitle: learningUnits[0].title,
    question: learningUnits[0].question.stem,
    userAnswer: '因为这部分内容比较抽象，所以需要多举例。',
    standardPoints: [
      '内在认知负荷来自知识元素之间的依赖关系。',
      '直接删减核心信息会改变学习目标。',
      '更合理的是拆分顺序、增加脚手架，而不是删掉核心概念。',
    ],
    errorReason: '回答只提到“抽象”，没有说明复杂性来自知识结构，也没有说明为什么不能直接删减核心内容。',
    sourceRefs: learningUnits[0].sourceRefs,
    reviewStatus: '待复习',
  },
]
