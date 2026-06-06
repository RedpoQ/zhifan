export type MockSource = {
  id: string
  documentTitle: string
  page: number
  section?: string
  excerpt: string
}

export const mockSources: MockSource[] = [
  {
    id: 'source-001',
    documentTitle: '深度学习入门：基于 Python 的理论与实现.pdf',
    page: 87,
    section: '第四章 神经网络的学习',
    excerpt:
      '神经网络的学习中的“指标”称为损失函数（loss function）。这个损失函数可以使用任意函数，但一般用均方误差和交叉熵误差等。',
  },
  {
    id: 'source-002',
    documentTitle: '深度学习入门：基于 Python 的理论与实现.pdf',
    page: 89,
    section: '第四章 神经网络的学习',
    excerpt:
      '除了均方误差之外，交叉熵误差（cross entropy error）也经常被用作损失函数。',
  },
]

export const mockQuizSource: MockSource = {
  id: 'source-quiz-001',
  documentTitle: '多媒体学习的认知原理.pdf',
  page: 45,
  section: '第 3 段',
  excerpt:
    '认知负荷主要分为三类：内在认知负荷取决于学习材料本身的复杂程度和学习者的先验知识；外在认知负荷由不良的教学设计引起；相关认知负荷则与图式的构建和自动化有关。',
}

export const mockWrongReviewSource: MockSource = {
  id: 'source-review-001',
  documentTitle: '分布式系统设计原理.pdf',
  page: 102,
  section: '第四章：微服务架构模式',
  excerpt:
    '微服务的主要挑战在于治理，但其带来的独立部署能力是现代云原生应用中不可忽视的优势。',
}
