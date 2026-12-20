import { describe, expect, it } from 'vitest'

import { explainerModels, modelCapsuleLabel } from './explainer-models'

describe('explainerModels（本节模型候选的唯一派生规则）', () => {
  it('本节讲解排第一，其余按会话顺序追加', () => {
    const models = explainerModels(
      [
        { artifactId: 'art-other', artifactKind: 'interactive_html', title: '别的模型' },
        { artifactId: 'art-current', artifactKind: 'interactive_html', title: '本节' },
      ],
      { artifactId: 'art-current', title: '本节' },
    )
    expect(models.map((model) => model.artifactId)).toEqual(['art-current', 'art-other'])
  })

  it('只收 interactive_html；交互卡与缺 id 的引用不进候选', () => {
    const models = explainerModels(
      [
        { artifactId: 'art-openui', artifactKind: 'openui' },
        { artifactId: 'art-lesson', artifactKind: 'lesson' },
        { artifactId: '   ', artifactKind: 'interactive_html' },
        { artifactId: 'art-ok', artifactKind: 'interactive_html', title: '可行' },
      ],
      null,
    )
    expect(models.map((model) => model.artifactId)).toEqual(['art-ok'])
  })

  it('同一个 artifact 只留一行（后端原地刷新同一 id）', () => {
    const models = explainerModels(
      [
        { artifactId: 'art-1', artifactKind: 'interactive_html', title: '第一版' },
        { artifactId: 'art-1', artifactKind: 'interactive_html', title: '刷新后' },
      ],
      { artifactId: 'art-1', title: '本节' },
    )
    expect(models).toHaveLength(1)
  })

  it('会话里没有引用时，本节讲解仍是唯一候选', () => {
    expect(explainerModels([], { artifactId: 'art-live', title: '本节' })).toEqual([
      { artifactId: 'art-live', title: '本节' },
    ])
    expect(explainerModels([], null)).toEqual([])
  })

  it('胶囊条的名字只有一份：模型 1 / 模型 2，带标题时附加标题区分', () => {
    expect(modelCapsuleLabel(1)).toBe('模型 1')
    expect(modelCapsuleLabel(2)).toBe('模型 2')
    expect(modelCapsuleLabel(2, '树结构')).toBe('模型 2 · 树结构')
  })
})
