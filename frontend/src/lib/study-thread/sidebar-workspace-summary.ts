/**
 * 侧栏「继续学习」摘要的唯一派生入口（#1156）。
 *
 * 只读取 `GET /api/study-threads` 的只读投影字段：名称、学习问题、目标指针、
 * 恢复断点/下一步与记录摘要。不把自述、未判定或单次作答写成掌握结论，也不从
 * 资料单元的 `keyPoints` / `difficulties` 自行拼学习结构。
 */
import type {
  StudyThreadSummary,
  ThreadRecordBucket,
  ThreadRecordSummaryItem,
} from '@/lib/clients/study-threads'
import { studyThreadPath, studyThreadQuizPath } from '@/lib/routes'

const BUCKET_LABELS: Record<ThreadRecordBucket, string> = {
  progress: '最近记录',
  needs_help: '当前需要帮助',
  to_verify: '待验证',
}

const INITIAL_STATUS = '还没有学习记录，先从这个学习问题开始。'

export type SidebarWorkspaceSummary = {
  threadId: string
  name: string
  learningProblem: string | null
  objectiveSealed: boolean
  status: string
  nextAction: string | null
  positionLabel: string
  continueLabel: string
  continuePath: string
}

function cleanText(value: string | null | undefined): string | null {
  const text = value?.trim()
  return text ? text : null
}

function firstLine(value: string | null | undefined): string | null {
  const text = cleanText(value)
  const line = text?.split('\n')[0]?.trim()
  return line || null
}

function statusFor(
  thread: StudyThreadSummary,
): { text: string; latest: ThreadRecordSummaryItem | null; withdrawn: boolean } {
  const summary = thread.recordSummary
  if (summary?.state === 'withdrawn') {
    return {
      text: cleanText(summary.limitations?.[0]) ?? '这条学习记录已撤回，不再据此显示进展',
      latest: null,
      withdrawn: true,
    }
  }
  const latest = summary?.items[0]
  if (summary && latest) {
    const parts = [`${BUCKET_LABELS[latest.bucket]}：${latest.taskLabel} · ${latest.basis}`]
    const otherHelp = summary.needsHelp.filter((item) => item !== latest).length
    if (otherHelp > 0) parts.push(`另有 ${otherHelp} 项需要帮助`)
    return { text: parts.join('；'), latest, withdrawn: false }
  }
  if (summary?.state === 'no_records') {
    return { text: INITIAL_STATUS, latest: null, withdrawn: false }
  }
  const checkpoint = cleanText(thread.checkpointSummary)
  const nextAction = cleanText(thread.nextAction)
  if (checkpoint || nextAction) {
    const parts: string[] = []
    if (checkpoint) parts.push(`上次断点：${checkpoint}`)
    if (nextAction) parts.push(`下一步：${nextAction}`)
    return { text: parts.join(' · '), latest: null, withdrawn: false }
  }
  return { text: INITIAL_STATUS, latest: null, withdrawn: false }
}

function positionFor(
  thread: StudyThreadSummary,
  latest: ThreadRecordSummaryItem | null,
  hasRecentActivity: boolean,
): { label: string; to: string } {
  if (latest) {
    const label = `「${latest.taskLabel}」`
    if (latest.record.kind === 'challenge') {
      return { label: `演练题${label}`, to: studyThreadQuizPath(thread.id) }
    }
    if (latest.record.kind === 'practice_pack') {
      return { label: `题包题目${label}`, to: studyThreadQuizPath(thread.id) }
    }
    if (latest.record.kind === 'checkpoint') {
      return { label: `学习记录${label}`, to: studyThreadPath(thread.id) }
    }
    return { label: `最近学习${label}`, to: studyThreadPath(thread.id) }
  }
  if (hasRecentActivity) {
    const position = cleanText(thread.nextAction) ?? cleanText(thread.checkpointSummary)
    if (position) return { label: position, to: studyThreadPath(thread.id) }
  }
  return { label: '尚未开始', to: studyThreadPath(thread.id) }
}

export function buildSidebarWorkspaceSummary(
  thread: StudyThreadSummary,
): SidebarWorkspaceSummary {
  const problemStatement = cleanText(thread.problemStatement)
  const name = cleanText(thread.title) ?? firstLine(problemStatement) ?? '未命名学习空间'
  const learningProblem = problemStatement && problemStatement !== name ? problemStatement : null
  const { text: status, latest, withdrawn } = statusFor(thread)
  const hasRecentActivity =
    latest !== null ||
    (thread.recordSummary == null &&
      Boolean(cleanText(thread.nextAction) || cleanText(thread.checkpointSummary)))
  const position = positionFor(thread, latest, hasRecentActivity)
  const continueLabel = hasRecentActivity || withdrawn ? '继续学习' : '开始学习'
  return {
    threadId: thread.id,
    name,
    learningProblem,
    objectiveSealed: Boolean(cleanText(thread.objectiveVersionId)),
    status,
    nextAction: hasRecentActivity ? cleanText(thread.nextAction) : null,
    positionLabel: withdrawn ? '学习记录已撤回' : position.label,
    continueLabel,
    continuePath: position.to,
  }
}
