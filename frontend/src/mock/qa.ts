export type MockQA = {
  question: string
  answerTitle: string
  answerLead: string
  answerHighlight: string
  answerDetails: string[]
  citations: string[]
}

export const mockQA: MockQA = {
  question:
    '请基于《深度学习入门：基于 Python 的理论与实现》第四章的内容，解释一下什么是损失函数，并举例说明。',
  answerTitle: '知返 AI 解析',
  answerLead:
    '在神经网络的学习中，损失函数是衡量当前模型输出与监督数据之间偏差程度的指标，用来判断网络表现是否还需要继续优化。',
  answerHighlight:
    '损失函数表示神经网络性能的“恶劣程度”，也可以理解为当前网络对监督数据在多大程度上不拟合、不一致。',
  answerDetails: [
    '均方误差通常用于回归问题，关注模型预测值与真实值之间的平方差。',
    '交叉熵误差通常用于分类问题，更适合衡量正确类别概率分布的偏离程度。',
  ],
  citations: ['source-001', 'source-002'],
}
