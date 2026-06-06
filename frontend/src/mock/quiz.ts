export type QuizOption = {
  key: 'A' | 'B' | 'C' | 'D'
  text: string
}

export type MockQuiz = {
  id: string
  title: string
  description: string
  progressText: string
  question: string
  options: QuizOption[]
  selectedOption?: QuizOption['key']
  correctAnswer: QuizOption['key']
  sourceIds: string[]
}

export type MockWrongReview = {
  id: string
  question: string
  options: QuizOption[]
  userAnswer: QuizOption['key']
  correctAnswer: QuizOption['key']
  explanation: string
  reviewSuggestion: string
  relatedPoints: string[]
  sourceIds: string[]
}

export const mockQuiz: MockQuiz = {
  id: 'quiz-001',
  title: '当前测验：认知负荷理论',
  description: '测试你对多媒体学习原则的理解。',
  progressText: '第 1 / 5 题',
  question:
    '根据斯威勒的认知负荷理论，以下哪种负荷是由学习材料本身的固有复杂性引起的，且在不改变学习目标的情况下无法直接降低？',
  options: [
    { key: 'A', text: '外在认知负荷' },
    { key: 'B', text: '内在认知负荷' },
    { key: 'C', text: '相关认知负荷' },
    { key: 'D', text: '交互认知负荷' },
  ],
  selectedOption: 'B',
  correctAnswer: 'B',
  sourceIds: ['source-quiz-001'],
}

export const mockWrongReview: MockWrongReview = {
  id: 'wrong-001',
  question:
    '在设计系统架构时，微服务相比单体应用的主要优势是什么？',
  options: [
    { key: 'A', text: '降低了系统的整体复杂度，使得部署和维护更加简单直接。' },
    { key: 'B', text: '提高了系统的可扩展性和独立部署能力，便于按模块独立演进。' },
    { key: 'C', text: '消除了服务间通信的网络延迟问题。' },
    { key: 'D', text: '强制所有服务使用相同的编程语言和技术栈。' },
  ],
  userAnswer: 'A',
  correctAnswer: 'B',
  explanation:
    '微服务架构并不能降低整体复杂度，相反，它往往会引入分布式系统的复杂性，如网络延迟、数据一致性和服务发现等。其核心优势在于解耦：将大型单体应用拆分为小型、独立的服务，使得各个服务可以独立扩展、独立部署，并便于按模块持续演进。',
  reviewSuggestion:
    '你似乎将微服务的“业务解耦”与“系统复杂度降低”混淆。建议复习单体架构与微服务的对比图表。',
  relatedPoints: ['CAP 定理', '服务发现', '独立部署'],
  sourceIds: ['source-review-001'],
}
