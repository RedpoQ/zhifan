/**
 * 单槽「下一步」的派生规则（纯函数，无状态、无请求）。
 *
 * 只允许两种输入：**当前视图已经加载到的事实**，以及引用里本来就有的 ID。
 * 因此这里不排序、不预测队列、不算掌握度、不猜「应该学什么」——它只回答
 * 「用手里这份真实数据，还走得动哪一步」。
 *
 * 失败/未知一律返回空数组：调用方（{@link NextStepBar}）据此**整条不渲染**。
 * 宁可不显示，也不给一个看起来能点的假按钮。
 */

import type { LearningUnitResponse } from '@/lib/api-types'
import type { ReviewSession } from '@/lib/clients/review'

import type { ContentRef } from './content-ref'

/** 「打开工作区里的内容」的步骤：渲染成按钮，回调 `openContent`。 */
export type ContentNextStep = {
  /** 稳定的 UI key（同一批步骤里唯一），不是领域 ID。 */
  id: string
  label: string
  content: ContentRef
  to?: undefined
}

/**
 * 「去一个页面」的步骤：页面不在工作区里，没有内容引用可打开。
 * 由 `NextStepBar` 自己渲染成 `<Link>`/`<a>`，不经过宿主的 `onOpen`。
 */
export type RouteNextStep = {
  id: string
  label: string
  to: string
  content?: undefined
}

export type NextStep = ContentNextStep | RouteNextStep

/**
 * 阅读视图的兄弟单元步骤。
 *
 * 事实来源：`GET /api/documents/{id}/learning-units` 返回的单元顺序（同一个响应
 * 里同时给出 `documentId` 与单元 `id`，所以能直接构造 `reading` 引用）。
 * 单元列表没加载到、加载失败、或当前单元不在列表里，都返回空数组。
 */
export function readingSiblingSteps(input: {
  learningUnitId: string | null
  units: LearningUnitResponse[] | null
}): NextStep[] {
  const { learningUnitId, units } = input
  if (!learningUnitId || !units || units.length === 0) return []
  const index = units.findIndex((unit) => unit.id === learningUnitId)
  if (index < 0) return []

  const steps: NextStep[] = []
  const previous = units[index - 1]
  const next = units[index + 1]
  if (previous) {
    steps.push({
      id: `previous:${previous.id}`,
      label: '上一个单元',
      content: { kind: 'reading', documentId: previous.documentId, unitId: previous.id },
    })
  }
  if (next) {
    steps.push({
      id: `next:${next.id}`,
      label: '下一个单元',
      content: { kind: 'reading', documentId: next.documentId, unitId: next.id },
    })
  }
  return steps
}

/**
 * 笔记视图的「这条笔记的复习走到哪一步了」。
 *
 * 事实来源：`GET /api/review-sessions?scopeKind=note`（`api/review_sessions.py`）
 * 返回的会话自带 `scopeKind` 与 `scope`，所以能按 `scope.noteId` 认出属于本笔记的会话。
 *
 * 接口只支持 `scopeKind` 过滤（没有 `noteId` 参数）并有一个上限，所以调用方拿到的是
 * **一个窗口**。窗口可能被截断时（`truncated` = 响应条数达到请求的 `limit`）不得断言
 * 「没有」：那会在用户有更多会话时变成假话。
 *
 * 陈述的四种真实状态：
 *
 * - 窗口完整、且没有任何会话 → 「这条笔记还没有复习任务」，链接到复习页；
 * - 窗口可能被截断、窗口内也没有会话 → 「复习记录较多，无法确认这条笔记是否已有任务」
 *   + 同一个复习页链接（陈述的是「不知道」，不是「没有」，且仍给出真实可执行的一步）；
 * - 有 `prepared`/`active` 会话 → 一条「有 N 个进行中的复习」，打开第一条
 *   （顺序沿用接口返回顺序，不排序、不猜哪条更该做）；
 * - 窗口完整、只有已结束（`completed`/`abandoned`）→ 没有可执行动作，整条不渲染。
 *
 * 窗口满员时即使窗口内已看到本笔记的已结束会话，也不能因此断言「没有进行中的」：
 * 自述尝试也是 note 级会话且会占满 200 条窗口，真正待复习的会话可能落在窗口外。
 * 所以「无进行中」这一分支与「无会话」分支共用同一个截断保护，不会整条消失。
 *
 * `sessions` 为 `null` 表示还没加载到或加载失败：返回空数组，**不显示 0**。
 */
export function noteReviewSteps(input: {
  noteId: string
  sessions: readonly ReviewSession[] | null
  /** 响应条数达到请求的 `limit`：窗口可能被截断，「没有」就成了不可验证的断言。 */
  truncated: boolean
}): NextStep[] {
  const { noteId, sessions, truncated } = input
  if (!sessions) return []

  const forNote = sessions.filter(
    (session) =>
      session.scopeKind === 'note' &&
      typeof session.scope === 'object' &&
      session.scope !== null &&
      'noteId' in session.scope &&
      session.scope.noteId === noteId,
  )

  if (forNote.length === 0 && !truncated) {
    return [
      {
        id: 'note-review:start',
        label: '这条笔记还没有复习任务',
        to: '/review',
      },
    ]
  }

  const inProgress = forNote.filter(
    (session) => session.state === 'prepared' || session.state === 'active',
  )
  const session = inProgress[0]
  if (!session) {
    // 窗口可能被截断时看不到全部 note 级会话：进行中的复习可能落在窗口外，
    // 不能因为「窗口里没有」就让整条消失、把学习者读成「这条笔记没有任务」。
    if (!truncated) return []
    return [
      {
        id: 'note-review:window-truncated',
        label: '复习记录较多，无法确认这条笔记是否已有任务',
        to: '/review',
      },
    ]
  }

  return [
    {
      id: `note-review:${session.id}`,
      label: `有 ${inProgress.length} 个进行中的复习`,
      content: { kind: 'review', id: session.id },
    },
  ]
}

/** 复习会话里的转教学片段能打开成什么。 */
export type TeachingArtifactTarget =
  | { status: 'openable'; step: NextStep }
  | { status: 'unsupported'; reason: string }
  | null

/**
 * 转教学片段 → 可打开的内容（只覆盖已有渲染器的 kind）。
 *
 * - `openui`：`GET /api/artifacts/{artifactId}` 已在，交互视图已注册 → 可打开；
 * - `note`：笔记渲染器已注册，`note` 引用只需要 ID → 可打开；
 * - `document` / `lesson`：注册表里是**占位**（`PENDING_CONTENT_KINDS`），
 *   打开只会看到「视图尚未接入」，所以这里明确返回不支持，不造假按钮；
 * - 没有 `artifactId`：事实缺失 → `null`（整项不渲染）。
 */
export function teachingArtifactTarget(segment: {
  artifactKind: string | null
  artifactId: string | null
}): TeachingArtifactTarget {
  const { artifactKind, artifactId } = segment
  if (!artifactKind || !artifactId) return null

  if (artifactKind === 'openui') {
    return {
      status: 'openable',
      step: {
        id: `teaching:openui:${artifactId}`,
        label: '打开教学交互视图',
        content: { kind: 'openui', id: artifactId },
      },
    }
  }
  if (artifactKind === 'note') {
    return {
      status: 'openable',
      step: {
        id: `teaching:note:${artifactId}`,
        label: '打开教学笔记',
        content: { kind: 'note', id: artifactId },
      },
    }
  }
  if (artifactKind === 'document' || artifactKind === 'lesson') {
    return {
      status: 'unsupported',
      reason: '资料/教学本体的视图当前是占位，不能在工作区打开',
    }
  }
  return null
}

/**
 * 转教学片段列表 → 下一步步骤（按内容身份去重）。
 *
 * 只有能真正打开成视图的片段会变成按钮；不支持的 kind 用 `teachingArtifactTarget`
 * 的 `reason` 在列表里陈述，不出现在这里。
 */
export function teachingArtifactSteps(
  segments: readonly { artifactKind: string | null; artifactId: string | null }[],
): NextStep[] {
  const seen = new Set<string>()
  const steps: NextStep[] = []
  for (const segment of segments) {
    const target = teachingArtifactTarget(segment)
    if (!target || target.status !== 'openable') continue
    if (seen.has(target.step.id)) continue
    seen.add(target.step.id)
    steps.push(target.step)
  }
  return steps
}
