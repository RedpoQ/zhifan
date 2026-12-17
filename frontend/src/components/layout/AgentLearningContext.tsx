import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { agentSession, type AgentContextSelection } from '@/lib/agent/session-store'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import { getLearningUnits } from '@/lib/api'
import {
  getMemoryControls,
  grantMemorySource,
  revokeMemorySource,
  type LearningMaterialView,
  type LearningSelectionView,
  type MemoryControlsView,
  type RecallProjectionView,
} from '@/lib/clients/agent'
import { listGoals } from '@/lib/clients/goals'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { PersonalFactsPreview } from './PersonalFactsPreview'

/**
 * 学习状态快照（`learningState`）的预览：逐字段渲染发送给模型的**全部**内容。
 *
 * 三种状态互不混用（ADR agent-learning-loop-continuity §1.3.8）：
 * - `prepared` 准备发送：预览接口返回、尚未创建 run；
 * - `sent` 实际发送：该 run 自己存下的 `learningContext`（注明 run 编号），不是重新解析；
 * - 未提供：`null`、`{state: 'not_provided'}`、`omitted > 0` 的截断——显示「未提供」「已截断 N 条」，
 *   绝不显示成 0 或空。
 *
 * 字段路径与后端 `render_context_sections()` 的 JSON 逐一对应（数组记为 `path[]`）；
 * 面板不挑字段，所以「面板字段集合 == prompt 字段集合」靠遍历而不是靠手写清单成立。
 */
type StateField = { path: string; value: unknown; parent: Record<string, unknown> | null }

function collectStateFields(
  value: unknown,
  path: string,
  parent: Record<string, unknown> | null,
  into: StateField[],
): StateField[] {
  if (Array.isArray(value)) {
    if (value.length === 0) {
      into.push({ path: `${path}[]`, value, parent })
    } else {
      for (const child of value) collectStateFields(child, `${path}[]`, parent, into)
    }
    return into
  }
  if (value !== null && typeof value === 'object') {
    const record = value as Record<string, unknown>
    const keys = Object.keys(record)
    if (keys.length === 0) {
      into.push({ path, value, parent })
    } else {
      for (const key of keys) {
        collectStateFields(record[key], path ? `${path}.${key}` : key, record, into)
      }
    }
    return into
  }
  into.push({ path, value, parent })
  return into
}

function describeStateField(field: StateField): { text: string; provided: boolean } {
  const { path, value, parent } = field
  const key = path.slice(path.lastIndexOf('.') + 1).replace(/\[\]$/, '')
  if (value === null || value === undefined) return { text: '未提供', provided: false }
  if (key === 'state' && value === 'not_provided') return { text: '未提供', provided: false }
  if (key === 'omitted' && typeof value === 'number') {
    return value > 0
      ? { text: `已截断 ${value} 条未显示`, provided: false }
      : { text: '未截断', provided: true }
  }
  if (Array.isArray(value)) {
    const omitted = typeof parent?.omitted === 'number' ? parent.omitted : 0
    return omitted > 0
      ? { text: `未提供（已截断 ${omitted} 条）`, provided: false }
      : { text: '（空）', provided: true }
  }
  if (key === 'count' && typeof value === 'number' && parent?.countComplete === false) {
    return { text: `${value}（下界：读取窗口已满，可能更多）`, provided: true }
  }
  if (typeof value === 'object') return { text: '（空）', provided: true }
  if (typeof value === 'boolean') return { text: value ? '是' : '否', provided: true }
  return { text: String(value), provided: true }
}

const STATE_GROUP_LABELS: Record<string, string> = {
  user_reported: '用户自己报告的',
  system_judged: '系统判定的',
  observed: '系统观察到的',
}

function LearningStateView({
  state,
  status,
  runId,
}: {
  state: Record<string, unknown>
  status: 'prepared' | 'sent'
  runId?: string
}) {
  const fields = collectStateFields(state, '', null, [])
  return (
    <details
      data-testid={`agent-learning-state-${status}`}
      data-state-status={status}
      className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <summary className="cursor-pointer select-none text-[var(--secondary)] hover:text-[var(--ink)]">
        {status === 'prepared' ? '查看即将附带的学习记录详情' : '查看本轮已发送的学习记录详情'}
      </summary>
      <div className="mt-2 space-y-1 border-t border-[var(--border-soft)] pt-2">
        <p data-testid={`agent-learning-state-${status}-title`} className="text-[var(--secondary)]">
          {status === 'prepared'
            ? '准备发送（发送前预览，尚未发出）'
            : `本轮实际发送（记录编号 ${runId ?? '未知'}）`}
        </p>
        {Object.keys(state).map((group) => (
          <div key={group} data-testid={`agent-learning-state-group-${group}`} className="space-y-1">
            <p className="text-[var(--ink)]">
              {STATE_GROUP_LABELS[group] ?? group}
            </p>
            <dl className="space-y-1 pl-2">
              {fields
                .filter((field) => field.path === group || /^[^.[]+/.exec(field.path)?.[0] === group)
                .map((field, index) => {
                  const described = describeStateField(field)
                  return (
                    <div
                      key={`${field.path}#${index}`}
                      data-field-path={field.path}
                      data-field-provided={described.provided ? 'yes' : 'no'}
                    >
                      <dt className="inline break-all text-[var(--secondary)]">{field.path}：</dt>
                      <dd
                        className={
                          described.provided
                            ? 'inline break-all text-[var(--ink)]'
                            : 'inline break-all text-[var(--secondary)]'
                        }
                      >
                        {described.text}
                      </dd>
                    </div>
                  )
                })}
            </dl>
          </div>
        ))}
      </div>
    </details>
  )
}

/**
 * 显式学习上下文：可选目标 + 可选的当前资料学习单元。
 *
 * 两个不变量：
 * - 列表与预览**按需加载**（展开时才读），面板打开不额外发请求；
 * - 选中后的预览正文就是发送内容（同一服务端解析函数），改动选择立即重新预览，
 *   因此"看到的是旧的、发出去是新的"这条路径被服务端 stamp 一起挡住。
 */
function MaterialPreview({ material }: { material: LearningMaterialView }) {
  const segmentIndex = material.segmentIndex ?? 1
  const segmentCount = material.segmentCount ?? 1
  const segmentStart = material.segmentCharStart ?? 0
  const segmentEnd = material.segmentCharEnd ?? material.charCount
  const totalChars = material.totalChars ?? material.charCount
  const nextSegment = material.nextSegment ?? null
  const outline = material.outline ?? []
  const hasUnread = nextSegment !== null && segmentCount > 1
  return (
    <div data-testid="agent-context-preview" className="mt-2 space-y-1">
      <p className="text-xs text-[var(--secondary)]">
        将发送「{material.unitTitle}」第 {segmentIndex}/{segmentCount} 段节选：{material.charCount} 字
        （字符 {segmentStart}–{segmentEnd}，全文 {totalChars} 字）
        {!hasUnread && material.truncated
          ? `（只发送前 ${material.limitChars} 字，其余你看不到、模型也看不到）`
          : ''}
      </p>
      <p className="text-xs text-[var(--secondary)]">
        资料标题：{material.documentTitle || '（读取不到标题）'} · 学习单元：{material.unitTitle}
      </p>
      {hasUnread ? (
        <p data-testid="agent-context-unread" className="text-xs leading-5 text-[var(--secondary)]">
          未读范围：第 {nextSegment}–{segmentCount} 段，字符 {segmentEnd}–{totalChars}
          （还有 {totalChars - segmentEnd} 字未发送）。下一段：第 {nextSegment} 段；需要继续阅读时可用
          document.read_unit(segment={nextSegment}) 继续读取本单元（调用参数：documentId=&quot;{material.documentId}&quot;,
          unitId=&quot;{material.learningUnitId}&quot;）；不要假装读过全文。
        </p>
      ) : null}
      {segmentCount > 1 && outline.length ? (
        <ul data-testid="agent-context-outline" className="space-y-0.5 text-xs leading-5 text-[var(--secondary)]">
          {outline.map((entry) => {
            const titles = entry.sections.length
              ? entry.sections.join(' / ')
              : entry.section || '（无小节标题）'
            return (
              <li key={entry.index}>
                {entry.index === segmentIndex ? '当前段 ' : ''}第 {entry.index} 段（字符 {entry.charStart}–{entry.charEnd}，
                {entry.charCount} 字）：{titles}
              </li>
            )
          })}
        </ul>
      ) : null}
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5 text-[var(--ink)]">
        {material.excerpt}
      </pre>
      {material.limitations.length ? (
        <ul data-testid="agent-context-limitations" className="space-y-1 text-xs leading-5 text-[var(--secondary)]">
          {material.limitations.map((limitation) => (
            <li key={limitation}>材料限制：{limitation}</li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

function SelectionPreview({
  selection,
  status,
}: {
  selection: LearningSelectionView
  status: 'prepared' | 'sent'
}) {
  return (
    <div
      data-testid={`agent-context-selection-${status}`}
      className="mt-2 space-y-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <p className="text-[var(--secondary)]">
        {status === 'prepared' ? '准备发送的选段' : '本轮实际发送的选段'}
      </p>
      <p className="break-words text-[var(--secondary)]">
        {selection.documentTitle || '（未知资料）'} · {selection.unitTitle || '（未知单元）'} · 修订{' '}
        {selection.contentRevisionId ?? '未知'} · 段落 {selection.blockId}
        {selection.pageNumber !== null ? ` · 第 ${selection.pageNumber} 页` : ''} · 字符{' '}
        {selection.charStart}–{selection.charEnd}
      </p>
      <blockquote className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-[var(--ink)]">
        {selection.quote}
      </blockquote>
    </div>
  )
}

function RecallPreview({
  recall,
  status,
  onRevoke,
  revokingRef,
  revokeError,
}: {
  recall: RecallProjectionView
  status: 'prepared' | 'sent'
  onRevoke?: (sourceRef: string) => void
  revokingRef?: string | null
  revokeError?: string | null
}) {
  const rows = Array.isArray(recall.candidates) ? recall.candidates : []
  return (
    <section
      data-testid={`agent-recall-${status}`}
      data-recall-state={recall.state}
      className="mt-2 space-y-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <p className="font-medium text-[var(--secondary)]">
        {status === 'prepared' ? '准备附带的相关旧记录（只读投影，不是证据）' : '本轮实际附带的相关旧记录（只读投影，不是证据）'}
      </p>
      {recall.state === 'unavailable' ? (
        <p data-testid="agent-recall-unavailable" className="text-[var(--secondary)]">
          当前学习范围没有授权召回旧记录。
        </p>
      ) : null}
      {recall.state === 'none' || (recall.state !== 'unavailable' && rows.length === 0) ? (
        <p data-testid="agent-recall-none" className="text-[var(--secondary)]">
          本次没有可引用的旧记录。
        </p>
      ) : null}
      {rows.length > 0 ? (
        <ol className="space-y-1">
          {rows.map((row, index) => {
            const ref = `${row.ref.domain}:${row.ref.id}`
            return (
              <li key={ref} data-testid="agent-recall-candidate" data-source-ref={ref}>
                <p className="text-[var(--ink)]">
                  {index + 1}. [{row.kind}] {row.summary}
                </p>
                <p className="text-[var(--secondary)]">
                  出处 {ref} · 发生于 {row.occurredOn ?? '时间未知'} · 来源状态{' '}
                  {row.provenance?.sourceState ?? 'ready'}
                  {row.authorizedBy === 'explicit_grant' ? ' · 已按当前范围显式授权' : ''}
                </p>
                {status === 'prepared' && onRevoke ? (
                  <Button
                    type="button"
                    variant="ghost"
                    className="mt-1 h-6 min-h-0 px-2 text-xs"
                    data-testid={`agent-recall-revoke-${ref}`}
                    onClick={() => onRevoke(ref)}
                    disabled={revokingRef === ref}
                  >
                    {revokingRef === ref ? '正在停用…' : '停用这条背景'}
                  </Button>
                ) : null}
              </li>
            )
          })}
        </ol>
      ) : null}
      {recall.omitted > 0 ? (
        <p className="text-[var(--secondary)]">
          另有 {recall.omitted} 条旧记录因本次预算没有发送。
        </p>
      ) : null}
      {recall.superseded > 0 ? (
        <p className="text-[var(--secondary)]">
          另有 {recall.superseded} 条旧记录的来源已经失效，本次没有引用。
        </p>
      ) : null}
      {revokeError ? (
        <p role="status" data-testid="agent-recall-revoke-error" className="text-[var(--secondary)]">
          {revokeError}
        </p>
      ) : null}
    </section>
  )
}

function errorText(reason: unknown, fallback: string): string {
  const message = reason instanceof Error ? reason.message.trim() : ''
  return message || fallback
}

function MemoryControlsPanel({
  boundScope,
  scopeLabel,
  controls,
  controlsError,
  grantSourceRef,
  granting,
  grantError,
  grantStatus,
  revokingRef,
  onGrantSourceRefChange,
  onGrant,
  onRevoke,
}: {
  boundScope: boolean
  scopeLabel: string
  controls: MemoryControlsView | null
  controlsError: string | null
  grantSourceRef: string
  granting: boolean
  grantError: string | null
  grantStatus: string | null
  revokingRef: string | null
  onGrantSourceRefChange: (value: string) => void
  onGrant: () => void
  onRevoke: (sourceRef: string) => void
}) {
  return (
    <section
      data-testid="agent-memory-controls"
      className="mt-2 space-y-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
    >
      <p className="font-medium text-[var(--secondary)]">参考的历史范围</p>
      <p data-testid="agent-memory-scope" className="text-[var(--secondary)]">
        授权只对当前范围生效：{scopeLabel}。不会继承到其他线程或范围，也不会发送原文；停用是全局的，之后未来召回不再使用且不能重新授权。
      </p>
      {!boundScope ? (
        <p data-testid="agent-memory-scope-unbound" className="text-[var(--secondary)]">
          先选择目标、资料单元或学习线程，才能按范围授权。
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor="agent-memory-grant-ref">
          要授权的来源引用
        </label>
        <input
          id="agent-memory-grant-ref"
          type="search"
          data-testid="agent-memory-grant-ref"
          value={grantSourceRef}
          onChange={(event) => onGrantSourceRefChange(event.target.value)}
          disabled={!boundScope || granting}
          placeholder="weakness_items:w-1"
          className="min-w-0 flex-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-xs text-[var(--ink)] disabled:opacity-50"
        />
        <Button
          type="button"
          variant="secondary"
          className="h-7 min-h-0 px-2 text-xs"
          data-testid="agent-memory-grant-submit"
          onClick={onGrant}
          disabled={!boundScope || granting || !grantSourceRef.trim()}
        >
          {granting ? '正在授权…' : '按当前范围授权'}
        </Button>
      </div>
      <p className="text-[var(--secondary)]">
        引用格式为「表:id」，只接受已有学习记录（如 weakness_items:… / answer_attempts:… / review_tasks:… / study_threads:…）。
      </p>
      {grantStatus ? (
        <p role="status" data-testid="agent-memory-grant-status" className="text-[var(--secondary)]">
          {grantStatus}
        </p>
      ) : null}
      {grantError ? (
        <p role="status" data-testid="agent-memory-grant-error" className="text-[var(--secondary)]">
          {grantError}
        </p>
      ) : null}
      {controlsError ? (
        <p role="status" data-testid="agent-memory-controls-error" className="text-[var(--secondary)]">
          {controlsError}
        </p>
      ) : null}
      {controls ? (
        <div data-testid="agent-memory-controls-list" className="space-y-1">
          <p data-testid="agent-memory-grants-summary" className="text-[var(--secondary)]">
            当前范围已授权：{controls.grants.length ? `${controls.grants.length} 条` : '暂无'}
          </p>
          {controls.grants.length ? (
            <ul className="space-y-1">
              {controls.grants.map((item) => (
                <li
                  key={item.id}
                  data-testid="agent-memory-grant-item"
                  data-source-ref={item.sourceRef}
                  className="flex flex-wrap items-center justify-between gap-2"
                >
                  <span className="break-all text-[var(--ink)]">{item.sourceRef}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-6 min-h-0 px-2 text-xs"
                    data-testid={`agent-memory-revoke-${item.sourceRef}`}
                    onClick={() => onRevoke(item.sourceRef)}
                    disabled={revokingRef === item.sourceRef}
                  >
                    {revokingRef === item.sourceRef ? '正在停用…' : '停用（全局）'}
                  </Button>
                </li>
              ))}
            </ul>
          ) : null}
          {controls.revocations.length ? (
            <p data-testid="agent-memory-revocations" className="break-all text-[var(--secondary)]">
              已全局停用（不会再被召回）：{controls.revocations.map((item) => item.sourceRef).join('、')}
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}

export function LearningContextSection() {
  const { context, run } = useAgentSession()
  // 该 run 自己存下的、真正发出去的上下文（回读，不是重新解析）。
  const sentState = run?.run?.learningContext?.learningState ?? null
  const sentSelection = run?.run?.learningContext?.selection ?? null
  const sentRecall = run?.run?.learningContext?.recall ?? null
  const sentPersonalFacts = run?.run?.learningContext?.personalFacts ?? null

  const [open, setOpen] = useState(false)
  const [revokingRef, setRevokingRef] = useState<string | null>(null)
  const [revokeError, setRevokeError] = useState<string | null>(null)
  const [memoryControls, setMemoryControls] = useState<MemoryControlsView | null>(null)
  const [memoryControlsError, setMemoryControlsError] = useState<string | null>(null)
  const [grantSourceRef, setGrantSourceRef] = useState('')
  const [granting, setGranting] = useState(false)
  const [grantError, setGrantError] = useState<string | null>(null)
  const [grantStatus, setGrantStatus] = useState<string | null>(null)
  const [memoryControlsOpen, setMemoryControlsOpen] = useState(false)
  const [goals, setGoals] = useState<{ id: string; name: string }[] | null>(null)
  const [loaded, setLoaded] = useState(false)
  const documentId = useCurrentDocumentId()
  const [units, setUnits] = useState<{ id: string; title: string }[]>([])
  const isThreadContext = Boolean(context.selection.studyThreadId)
  const boundScope = Boolean(
    context.selection.goalId ||
      (context.selection.documentId && context.selection.learningUnitId) ||
      context.selection.studyThreadId,
  )

  async function refreshMemoryControls(): Promise<void> {
    if (!boundScope) return
    try {
      const view = await getMemoryControls({
        goalId: context.selection.goalId,
        documentId: context.selection.documentId,
        learningUnitId: context.selection.learningUnitId,
        studyThreadId: context.selection.studyThreadId ?? null,
      })
      setMemoryControls(view)
      setMemoryControlsError(null)
    } catch (reason) {
      setMemoryControls(null)
      setMemoryControlsError(errorText(reason, '读取记忆授权失败，请稍后重试。'))
    }
  }

  async function revokeRecallSource(sourceRef: string) {
    setRevokingRef(sourceRef)
    setRevokeError(null)
    setGrantStatus(null)
    try {
      await revokeMemorySource(sourceRef)
    } catch (reason) {
      setRevokeError(errorText(reason, '停用背景失败，请稍后重试。'))
      setRevokingRef(null)
      return
    }
    try {
      await agentSession.setContext(context.selection)
    } catch {
      setRevokeError('这条背景已停用（未来召回不再使用），但刷新预览失败，请稍后重试。')
    }
    await refreshMemoryControls()
    setRevokingRef(null)
  }

  async function grantRecallSource() {
    const sourceRef = grantSourceRef.trim()
    if (!sourceRef || granting || !boundScope) return
    setGranting(true)
    setGrantError(null)
    setGrantStatus(null)
    try {
      await grantMemorySource({
        goalId: context.selection.goalId,
        documentId: context.selection.documentId,
        learningUnitId: context.selection.learningUnitId,
        studyThreadId: context.selection.studyThreadId ?? null,
        sourceRef,
      })
    } catch (reason) {
      setGrantError(errorText(reason, '授权背景失败，请稍后重试。'))
      setGranting(false)
      return
    }
    setGrantSourceRef('')
    try {
      await agentSession.setContext(context.selection)
      setGrantStatus('已按当前范围授权这条背景。')
    } catch {
      setGrantStatus('已按当前范围授权这条背景，但刷新预览失败，请稍后重试。')
    }
    await refreshMemoryControls()
    setGranting(false)
  }

  function loadGoals(): void {
    listGoals()
      .then((result) => {
        setGoals(
          result.goals
            .filter((goal) => goal.lifecycleStatus !== 'archived')
            .map((goal) => ({ id: goal.id, name: goal.name ?? goal.id })),
        )
      })
      .catch(() => setGoals([]))
  }

  useEffect(() => {
    if (!open || !documentId) return
    let cancelled = false
    getLearningUnits(documentId)
      .then((result) => {
        if (!cancelled) setUnits(result.units.map((unit) => ({ id: unit.id, title: unit.title })))
      })
      .catch(() => {
        if (!cancelled) setUnits([])
      })
    return () => {
      cancelled = true
    }
  }, [open, documentId])

  useEffect(() => {
    if (!boundScope) return
    let cancelled = false
    getMemoryControls({
      goalId: context.selection.goalId,
      documentId: context.selection.documentId,
      learningUnitId: context.selection.learningUnitId,
      studyThreadId: context.selection.studyThreadId ?? null,
    })
      .then((view) => {
        if (!cancelled) {
          setMemoryControls(view)
          setMemoryControlsError(null)
        }
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setMemoryControls(null)
          setMemoryControlsError(errorText(reason, '读取记忆授权失败，请稍后重试。'))
        }
      })
    return () => {
      cancelled = true
    }
  }, [
    boundScope,
    context.selection.goalId,
    context.selection.documentId,
    context.selection.learningUnitId,
    context.selection.studyThreadId,
  ])

  function change(patchValue: Partial<AgentContextSelection>) {
    // A unit always belongs to the document open right now; the id is part of the
    // selection so the preview and the run agree on which document it is.
    setGrantStatus(null)
    setGrantError(null)
    const next: AgentContextSelection = { ...context.selection, ...patchValue }
    if ('learningUnitId' in patchValue) {
      next.documentId = patchValue.learningUnitId ? documentId : null
    }
    if (!next.documentId) next.learningUnitId = null
    void agentSession.setContext(next)
  }

  useEffect(() => {
    // The open document changed while a unit from the old one was selected: drop
    // the unit instead of sending a material from a document the user left.
    if (!open) return
    const { learningUnitId, documentId: selectedDocumentId } = context.selection
    if (learningUnitId && selectedDocumentId !== documentId) {
      void agentSession.setContext({
        ...context.selection,
        documentId,
        learningUnitId: null,
      })
    }
  }, [open, documentId, context.selection])

  const selectedGoal = goals?.find((goal) => goal.id === context.selection.goalId) ?? null
  const selectedUnit =
    units.find((unit) => unit.id === context.selection.learningUnitId) ?? null
  const globalScope = context.selection.scope === 'global' && !isThreadContext
  const previewGoal = context.preview?.goal ?? null
  const previewMaterial = context.preview?.material ?? null
  const selectedPreview = context.preview?.selection ?? null
  const scopeLabelParts = [
    previewGoal?.name
      ? `目标「${previewGoal.name}」`
      : context.selection.goalId
        ? `目标 ${context.selection.goalId}`
        : null,
    previewMaterial?.unitTitle
      ? `单元「${previewMaterial.unitTitle}」`
      : context.selection.documentId && context.selection.learningUnitId
        ? `单元 ${context.selection.learningUnitId}`
        : null,
    context.selection.studyThreadId ? `学习线程 ${context.selection.studyThreadId}` : null,
  ].filter(Boolean)
  const memoryScopeLabel = scopeLabelParts.length
    ? scopeLabelParts.join(' · ')
    : '尚未绑定目标、资料单元或学习线程'
  const summary =
    globalScope
      ? '全局学习导航（参考全部已存学习记录，不绑定当前线程）'
      : previewGoal || previewMaterial || selectedPreview
        ? [
            previewGoal ? `目标「${previewGoal.name}」` : null,
            previewMaterial ? `单元「${previewMaterial.unitTitle}」` : null,
            selectedPreview
              ? `选段「${selectedPreview.unitTitle}」修订 ${selectedPreview.contentRevisionId ?? '未知'} · ${selectedPreview.quote.length} 字`
              : null,
          ]
            .filter(Boolean)
            .join(' · ')
        : '不关联目标，也不附加资料'

  if (isThreadContext) {
    return (
      <section data-testid="agent-learning-context" className="shrink-0 border-b border-[var(--border)] px-3 py-2">
        {context.error ? (
          <p role="status" data-testid="agent-context-error" className="mt-2 text-xs leading-5 text-[var(--secondary)]">
            {context.error}
          </p>
        ) : null}
        {context.stale ? (
          <div className="mt-2 space-y-1">
            <p role="status" data-testid="agent-context-stale" className="text-xs leading-5 text-[var(--secondary)]">
              草稿或课题内容有更新：确认后才能继续发送。
            </p>
            <Button
              variant="secondary"
              className="h-7 min-h-0 px-2 text-xs"
              data-testid="agent-context-confirm"
              onClick={() => void agentSession.confirmContext()}
              disabled={context.loading}
            >
              我确认，用最新内容发送
            </Button>
          </div>
        ) : null}
        <button
          type="button"
          className="flex w-full items-center justify-between text-left text-xs text-[var(--secondary)] transition-colors duration-[var(--duration-micro)] hover:text-[var(--ink)]"
          aria-expanded={memoryControlsOpen}
          data-testid="agent-memory-controls-toggle"
          onClick={() => setMemoryControlsOpen((value) => !value)}
        >
          <span>{memoryControlsOpen ? '收起历史范围' : '参考的历史范围'}</span>
          <span aria-hidden="true">{memoryControlsOpen ? '−' : '＋'}</span>
        </button>
        {memoryControlsOpen ? (
          <MemoryControlsPanel
            boundScope={boundScope}
            scopeLabel={memoryScopeLabel}
            controls={memoryControls}
            controlsError={memoryControlsError}
            grantSourceRef={grantSourceRef}
            granting={granting}
            grantError={grantError}
            grantStatus={grantStatus}
            revokingRef={revokingRef}
            onGrantSourceRefChange={setGrantSourceRef}
            onGrant={() => void grantRecallSource()}
            onRevoke={(sourceRef) => void revokeRecallSource(sourceRef)}
          />
        ) : null}
      </section>
    )
  }

  return (
    <section data-testid="agent-learning-context" className="shrink-0 border-b border-[var(--border)] px-3 py-2">
      <button
        type="button"
        className="flex w-full items-center justify-between text-left text-xs text-[var(--secondary)]"
        aria-expanded={open}
        data-testid="agent-context-toggle"
        onClick={() => {
          const next = !open
          setOpen(next)
          if (next && !loaded) {
            setLoaded(true)
            loadGoals()
          }
        }}
      >
        <span>{open ? '收起学习上下文' : '选择学习上下文（可选）'}</span>
        <span aria-hidden="true">{open ? '−' : '＋'}</span>
      </button>
      <p data-testid="agent-context-summary" className="mt-1 text-xs leading-5 text-[var(--secondary)]">
        本次：{summary}
      </p>
      {open ? (
        <div className="mt-2 space-y-2">
          <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-context-goal">学习目标</label>
          <select
            id="agent-context-goal"
            data-testid="agent-context-goal"
            value={context.selection.goalId ?? ''}
            onChange={(event) => change({ goalId: event.target.value || null })}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)]"
          >
            <option value="">不关联目标</option>
            {(goals ?? []).map((goal) => (
              <option key={goal.id} value={goal.id}>{goal.name}</option>
            ))}
          </select>
          {goals !== null && goals.length === 0 ? (
            <p className="text-xs text-[var(--secondary)]">还没有可关联的目标；可以先去 /goals 建一个，或者直接提问。</p>
          ) : null}
          <label className="block text-xs text-[var(--secondary)]" htmlFor="agent-context-unit">当前资料的学习单元</label>
          <select
            id="agent-context-unit"
            data-testid="agent-context-unit"
            value={context.selection.learningUnitId ?? ''}
            onChange={(event) => change({ learningUnitId: event.target.value || null })}
            disabled={!documentId || units.length === 0}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1 text-sm text-[var(--ink)]"
          >
            <option value="">不附加资料</option>
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>{unit.title}</option>
            ))}
          </select>
          {!documentId ? (
            <p className="text-xs text-[var(--secondary)]">当前页面没有资料；资料不是学习的前置条件，可以直接提问。</p>
          ) : null}
          {selectedGoal && !context.preview?.goal ? (
            <p className="text-xs text-[var(--secondary)]">正在准备「{selectedGoal.name}」的发送预览…</p>
          ) : null}
          {selectedUnit && !context.preview?.material ? (
            <p className="text-xs text-[var(--secondary)]">正在准备「{selectedUnit.title}」的发送预览…</p>
          ) : null}
        </div>
      ) : null}
      {context.loading ? (
        <p data-testid="agent-context-loading" className="mt-2 text-xs text-[var(--secondary)]">正在读取将要发送的内容…</p>
      ) : null}
      {context.error ? (
        <p role="status" data-testid="agent-context-error" className="mt-2 text-xs leading-5 text-[var(--secondary)]">
          {context.error}
        </p>
      ) : null}
      {context.stale ? (
        <div className="mt-2 space-y-1">
          <p role="status" data-testid="agent-context-stale" className="text-xs leading-5 text-[var(--secondary)]">
            学习上下文已经更新：下面是最新内容，确认后才能继续发送。
          </p>
          <Button
            variant="secondary"
            className="h-7 min-h-0 px-2 text-xs"
            data-testid="agent-context-confirm"
            onClick={() => void agentSession.confirmContext()}
            disabled={context.loading}
          >
            我确认，用上面的内容发送
          </Button>
        </div>
      ) : null}
      {open || boundScope || context.preview?.goal || context.preview?.material || selectedPreview || sentState || sentSelection || context.preview?.recall || sentRecall ? (
        <div
          data-testid="agent-context-details"
          className="max-h-56 space-y-2 overflow-y-auto pr-1"
        >
      {context.preview?.goal ? (
        <dl
          data-testid="agent-context-goal-preview"
          className="mt-2 space-y-1 rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-xs leading-5"
        >
          <div>
            <dt className="inline text-[var(--secondary)]">目标名称：</dt>
            <dd className="inline text-[var(--ink)]">{context.preview.goal.name}</dd>
          </div>
          {context.preview.goal.shortName ? (
            <div>
              <dt className="inline text-[var(--secondary)]">简称：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.shortName}</dd>
            </div>
          ) : null}
          {context.preview.goal.goalKind ? (
            <div>
              <dt className="inline text-[var(--secondary)]">类型：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.goalKind}</dd>
            </div>
          ) : null}
          {context.preview.goal.deadline ? (
            <div>
              <dt className="inline text-[var(--secondary)]">期望完成日期：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.deadline}</dd>
            </div>
          ) : null}
          {context.preview.goal.description ? (
            <div>
              <dt className="inline text-[var(--secondary)]">说明：</dt>
              <dd className="inline text-[var(--ink)]">{context.preview.goal.description}</dd>
              {context.preview.goal.descriptionTruncated ? (
                <span className="text-[var(--secondary)]">（目标说明已截断）</span>
              ) : null}
            </div>
          ) : null}
        </dl>
      ) : null}
      {context.preview?.material ? <MaterialPreview material={context.preview.material} /> : null}
      {selectedPreview ? <SelectionPreview selection={selectedPreview} status="prepared" /> : null}
      {sentSelection ? <SelectionPreview selection={sentSelection} status="sent" /> : null}
      {context.preview?.learningState ? (
        <LearningStateView state={context.preview.learningState} status="prepared" />
      ) : null}
      {sentState && run ? (
        <LearningStateView state={sentState} status="sent" runId={run.runId} />
      ) : null}
      {context.preview?.recall ? (
        <RecallPreview
          recall={context.preview.recall}
          status="prepared"
          onRevoke={(sourceRef) => void revokeRecallSource(sourceRef)}
          revokingRef={revokingRef}
          revokeError={revokeError}
        />
      ) : null}
      {sentRecall ? <RecallPreview recall={sentRecall} status="sent" /> : null}
      {context.preview?.personalFacts ? (
        <PersonalFactsPreview facts={context.preview.personalFacts} status="prepared" />
      ) : null}
      {sentPersonalFacts ? (
        <PersonalFactsPreview facts={sentPersonalFacts} status="sent" />
      ) : null}
      <MemoryControlsPanel
        boundScope={boundScope}
        scopeLabel={memoryScopeLabel}
        controls={boundScope ? memoryControls : null}
        controlsError={boundScope ? memoryControlsError : null}
        grantSourceRef={grantSourceRef}
        granting={granting}
        grantError={boundScope ? grantError : null}
        grantStatus={boundScope ? grantStatus : null}
        revokingRef={revokingRef}
        onGrantSourceRefChange={setGrantSourceRef}
        onGrant={() => void grantRecallSource()}
        onRevoke={(sourceRef) => void revokeRecallSource(sourceRef)}
      />
        </div>
      ) : null}
    </section>
  )
}
