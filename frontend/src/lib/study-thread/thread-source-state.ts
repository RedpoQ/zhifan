import type { SourceState } from '@/lib/clients/study-threads'

export type ThreadSourceMode = 'none' | 'ready' | 'invalid'

export function isThreadSourceReady(sourceState: SourceState | null | undefined): boolean {
  return Boolean(
    sourceState &&
      sourceState.status === 'ready' &&
      sourceState.source?.documentId &&
      sourceState.source?.learningUnitId,
  )
}

export function threadSourceMode(sourceState: SourceState | null | undefined): ThreadSourceMode {
  if (isThreadSourceReady(sourceState)) return 'ready'
  if (sourceState?.status === 'missing' || sourceState?.status === 'unlocatable') {
    return 'invalid'
  }
  return 'none'
}

export function threadSourceBindingKey(
  threadId: string | undefined,
  sourceState: SourceState | null | undefined,
): string {
  const source = sourceState?.source
  return [
    threadId ?? '',
    sourceState?.status ?? 'none',
    source?.documentId ?? '',
    source?.learningUnitId ?? '',
    source?.chunkId ?? '',
    source?.contentRevisionId ?? '',
  ].join(':')
}

export const THREAD_SOURCE_COPY = {
  bindAction: '去绑定资料',
  rebindAction: '重新绑定资料',
  freeTopicContinue: '当前为自由课题（未绑定资料），无资料也可继续讲解、写作、记笔记与自测。',
  freeTopicExplainerNotice: '未绑定资料：本次讲解基于一般知识，不是来自你的资料。',
  freeTopicPracticeNotice:
    '当前为自由课题（未绑定资料），无资料也可继续生成练习、作答与记笔记；如需对照原文或使用标准题，可去绑定资料。',
  freeTopicPracticeModelBlocked:
    '当前为自由课题（未绑定资料）；模型暂不可用，不绑定资料也可继续写作、记笔记与手动自测。',
  freeTopicStandardQuestionHint:
    '本单元标准题需绑定资料后可用；自由课题仍可直接手动出题或让 AI 出题。',
  freeTopicStandardQuestionModelBlocked:
    '本单元标准题需绑定资料后可用；模型暂不可用，自由课题仍可直接手动出题。',
  invalidSourceSummary(status: 'missing' | 'unlocatable'): string {
    return status === 'missing'
      ? '关联资料已缺失，暂无法使用依赖原文或资料单元的功能；你仍可继续写作、记笔记与手动自测，或重新绑定资料。'
      : '原文段落定位已失效，暂无法使用依赖原文或资料单元的功能；你仍可继续写作、记笔记与手动自测，或重新绑定资料。'
  },
  standardQuestionsBlocked(mode: 'none' | 'invalid'): string {
    return mode === 'invalid'
      ? '当前绑定的资料已失效，暂无法读取本单元标准题。你仍可继续手动出题，或重新绑定资料。'
      : '当前为自由课题（未绑定资料），暂无本单元标准题。你仍可继续手动出题，或去绑定资料后使用标准题。'
  },
  knowledgeMapTitle: '资料范围导图',
  knowledgeMapScopeHint:
    '范围：仅展示当前绑定资料已组织的学习单元（资料范围导图，不是主题范围导图）。',
  knowledgeMapNoDocument: '当前为自由课题（未绑定资料），没有资料范围导图。',
  knowledgeMapNoDocumentDetail:
    '知识导图仅展示当前绑定资料已组织的学习单元；自由课题没有资料范围导图。你可以去绑定已有资料或上传文档，也可以关闭导图继续学习。',
  knowledgeMapTriggerTitle: '资料范围导图（仅展示绑定资料已组织的学习单元）',
} as const
