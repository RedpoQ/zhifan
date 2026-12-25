/**
 * Agent 会话（草稿 / 对话 / 当前 run / 在途 createRun / 保存笔记）的唯一所有者。
 *
 * 为什么它不在组件里：`AgentDock` 只在工作台布局里挂载，进入设置页会被**卸载**
 * （S1 R2 的硬要求：不是 CSS 隐藏）。若草稿与 run 跟踪仍留在组件内，卸载就等于
 * 用户失去这次调用。所以所有权上提到这里，`AgentDock` 只是订阅者 + 渲染者。
 *
 * | 状态 | 所有者 | 面板卸载时 | 刷新后 |
 * | --- | --- | --- | --- |
 * | 输入草稿 | 本 store 的草稿单元 | 保留 | **不保留**（既有契约：仅本次工作台会话） |
 * | 当前 run 的轮询 | `AgentRunTracker` | 导航卸载继续，关闭面板停止（W-1） | 恢复：活动 run 继续跟踪，终态 run 显示真实终态 |
 * | 在途 `POST /agent/runs` | AbortController | 导航不中止，关闭面板中止（W-1） | 无从恢复，显示实际终态 |
 * | 对话（conversationId + 消息） | **SQLite `messages` 表** | 不变 | 经 `GET /conversations/{id}/messages` 恢复 |
 *
 * 会话记忆（`localStorage['zhifan.agent-session']`）只存「上次在看哪个对话/哪个
 * run」两个标识：它不是事实源，清掉只会丢"上次停在哪"，不会丢消息。事实只在
 * 服务端。显式「新对话」清掉记忆并换新的 conversationId，因此历史隔离。
 *
 * 教学节奏（`teachingMode`）**不在这里**：它是会话/线程级偏好，按作用域存
 * （`lib/agent/teaching-mode-preference.ts`）。切线程/切对话时读那个作用域自己的值，
 * 不是把上一个上下文的选择带过去，也不是一个全局默认值。
 */

import {
  AgentApiError,
  TERMINAL_RUN_STATES,
  cancelRun,
  confirmAction as requestConfirmAction,
  createRun,
  getLearningContext,
  getRun,
  getRunEvents,
  listConversationArtifacts,
  listMessages,
  rejectAction as requestRejectAction,
  requestCoachReview,
} from '@/lib/clients/agent'
import type {
  AgentEvent,
  CoachRecommendation,
  CoachRecommendationStatus,
  CoachReviewBasis,
  LearningContextPreview,
  LearningSelectionView,
  RequestCoachReviewInput,
  RunState,
  RunView,
  TeachingMode,
} from '@/lib/clients/agent'
import { modelGuidance } from '@/lib/model-guidance'
import { isCancellation } from '@/lib/cancellation'
import { AgentRunTracker, runBlocksSending, type RunTrackerSnapshot } from '@/lib/clients/agent-runs'
import {
  UNDELIVERED_REQUEST_MESSAGE,
  describeActionFailure,
  isUndeliveredRequest,
  projectToolActions,
  type ToolActionOutcome,
  type ToolActionView,
} from '@/lib/agent/tool-actions'
import {
  DEFAULT_TEACHING_MODE,
  resolveTeachingMode,
  writeTeachingMode,
} from '@/lib/agent/teaching-mode-preference'
import {
  NotesApiError,
  createNote,
  getNote,
  setNoteGoals,
} from '@/lib/clients/notes'
import {
  StudyThreadApiError,
  startCoachExplain as requestCoachExplain,
} from '@/lib/clients/study-threads'
import { artifactContentRef, openContent } from '@/lib/workspace/open-content'
import type { ReadingSelectionRequest } from '@/lib/workspace/reading-selection'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

/** 本次构建没有接入 Agent 对话时唯一的一句话（空状态与运行错误共用，文案归 model-guidance）。 */
export const RUNTIME_UNAVAILABLE_REASON = modelGuidance('no_runtime').detail

/** 「未选择提供商」的唯一文案：说“去选择”，不说“去配置 Key”。 */
export const NO_ACTIVE_PROVIDER_REASON = modelGuidance('no_active_provider').title

/** 会话记忆键：只有两个标识，不含任何对话内容。 */
export const AGENT_SESSION_STORAGE_KEY = 'zhifan.agent-session'

/** 恢复时一次最多读多少条消息（单页上限 200，超出靠"更早"分页读）。 */
const RESTORE_PAGE_SIZE = 200
/**
 * 对话记录本身只恢复最近几页；卡片不依赖这个深度——`GET /conversations/:id/artifacts`
 * 从 run_events 做窄投影，能找回任意早的卡片，避免每次刷新读几千条消息。
 */
const RESTORE_MAX_PAGES = 5

const AGENT_RUN_SOURCE = { getRun, getRunEvents, cancelRun }

/** 对话里的一条消息（服务端事实的只读投影）。 */
export type AgentMessage = {
  id: string
  seq: number
  role: string
  content: string
  refs: Record<string, unknown>[]
  createdAt: string | null
  recommendations?: CoachRecommendation[]
}

export type CoachReviewErrorKind =
  | 'busy'
  | 'model_not_configured'
  | 'thread_revision_stale'
  | 'submission_not_in_thread'
  | 'failed'

export type CoachReviewStartResult =
  | {
      ok: true
      runId: string
      conversationId: string
      /** 服务端声明的判定基准；客户端读不懂的基准为 `null`。 */
      reviewBasis: CoachReviewBasis | null
    }
  | {
      ok: false
      kind: CoachReviewErrorKind
      message: string
      reason: string | null
      blockedRunId?: string | null
    }

/**
 * 发起「解释这一步」失败的分类。每一项都对应一句可行动的用户文案：
 * `busy` 等当前回复结束、`model_not_configured` 去配置模型，其余可直重试。
 */
export type CoachExplainErrorKind =
  | 'busy'
  | 'model_not_configured'
  | 'recommendation_not_found'
  | 'recommendation_not_accepted'
  | 'recommendation_not_explain'
  | 'failed'

export type CoachExplainStartResult =
  | {
      ok: true
      runId: string
      conversationId: string
    }
  | {
      ok: false
      kind: CoachExplainErrorKind
      message: string
      reason: string | null
      blockedRunId?: string | null
    }

/** An explicitly selected saved answer, for the next ordinary message only. */
type SubmissionRef = { submissionArtifactId: string; submissionObservationId: string }

export type AgentContextSelection = {
  submissionRef?: SubmissionRef
  goalId: string | null
  documentId: string | null
  learningUnitId: string | null
  studyThreadId?: string | null
  /** The one reading selection confirmed in the workspace preview (#831). */
  selection?: ReadingSelectionRequest | null
  /** 今天默认的全局学习导航范围：不绑定线程、目标或资料。 */
  scope?: 'global'
}

export type AskSelectionResult =
  | { ok: true }
  | { ok: false; message: string }

/** 草稿局部求助的回执：只说明本地这次求助是否已送入隔离的干净对话。 */
export type AskDraftStepResult = AskSelectionResult

export type AskDraftStepInput = {
  /** 发起提示的笔记 id：面板只显示属于同一篇笔记的提示状态。 */
  noteId: string
  /** 这次求助对应的草稿修订（版本）；回复按它标明对应哪一版。 */
  noteRevision?: number
  /** 用户选中的那一步（只发这一段，不发整份私有草稿）。 */
  stepText: string
  question: string
  /** 用户明确填写的预期结果（可选，与选中的一步一起交给教练）。 */
  expectedResult?: string
  /** 用户明确填写的实际结果（可选，与选中的一步一起交给教练）。 */
  actualResult?: string
}

/**
 * 草稿局部提示的隔离运行快照（V4 A12）。
 *
 * 它与面板当前对话/run **分开**：不写 `conversationId` / `messages` / `sending` /
 * `error` / `activeReviewBasis`，也不进恢复记忆。服务端为提示新建一条干净对话，
 * 回复只经这条独立通道回到发起它的笔记面板，所以既不会把旧历史带进提示，
 * 也不会让提示出现在没有界面入口的孤儿对话里。
 */
export type DraftHintSnapshot =
  | { status: 'idle' }
  | { status: 'sending'; noteId: string; noteRevision?: number }
  | {
      status: 'running'
      noteId: string
      noteRevision?: number
      runId: string
      conversationId: string
      /** 服务端运行状态（事实）；还没到终态。 */
      runState: RunState
      /** 等待期间已收到的逐字回复（进度显示，不是最终回复）。 */
      text: string
      /** 轮询失败时的可读说明（仍在重试，不等于运行失败）。 */
      pollError: string | null
    }
  | {
      status: 'reading'
      noteId: string
      noteRevision?: number
      runId: string
      conversationId: string
    }
  | {
      status: 'reply'
      noteId: string
      noteRevision?: number
      runId: string
      conversationId: string
      /** 已随终态落盘的教练回复正文（非空）。 */
      text: string
    }
  | {
      status: 'stopped'
      noteId: string
      noteRevision?: number
      /**
       * 发送期就被停止/中止时为 null：客户端请求已经中止，但服务端可能还没
       * 返回过运行标识。
       */
      runId: string | null
      conversationId: string | null
      runState: RunState | null
    }
  | {
      status: 'failed'
      noteId: string
      noteRevision?: number
      /** 创建 run 就失败时为 null（服务端从未建出运行）。 */
      runId: string | null
      message: string
    }

/** 停止隔离提示运行的回执：失败不伪装成已停止。 */
export type DraftHintStopResult = { ok: true } | { ok: false; message: string }

export const EMPTY_CONTEXT_SELECTION: AgentContextSelection = {
  goalId: null,
  documentId: null,
  learningUnitId: null,
}

/** A reading selection preview is ephemeral: it never outlives its confirmation. */
function stripReadingSelection(selection: AgentContextSelection): AgentContextSelection {
  if (selection.selection === undefined) return selection
  const next = { ...selection }
  delete next.selection
  return next
}

function hasPersistentContext(selection: AgentContextSelection): boolean {
  return Boolean(
    selection.goalId ||
      (selection.documentId && selection.learningUnitId) ||
      selection.studyThreadId ||
      selection.submissionRef ||
      selection.scope === 'global',
  )
}

function selectionScopeKey(selection: AgentContextSelection): string {
  return JSON.stringify([
    selection.goalId ?? null,
    selection.documentId ?? null,
    selection.learningUnitId ?? null,
    selection.studyThreadId ?? null,
    selection.scope ?? null,
    selection.submissionRef?.submissionArtifactId ?? null,
    selection.submissionRef?.submissionObservationId ?? null,
  ])
}

function sameReadingSelection(
  left: ReadingSelectionRequest | null | undefined,
  right: ReadingSelectionRequest | null | undefined,
): boolean {
  if (!left || !right) return left == null && right == null
  return (
    left.documentId === right.documentId &&
    left.learningUnitId === right.learningUnitId &&
    left.contentRevisionId === right.contentRevisionId &&
    left.blockId === right.blockId &&
    left.charStart === right.charStart &&
    left.charEnd === right.charEnd &&
    left.quote === right.quote
  )
}

function sameContextSelection(
  left: AgentContextSelection,
  right: AgentContextSelection,
): boolean {
  return (
    selectionScopeKey(left) === selectionScopeKey(right) &&
    sameReadingSelection(left.selection, right.selection)
  )
}

function selectionPreviewMatches(
  view: LearningSelectionView | null | undefined,
  request: ReadingSelectionRequest,
): boolean {
  if (!view) return false
  return (
    view.documentId === request.documentId &&
    view.learningUnitId === request.learningUnitId &&
    view.contentRevisionId === request.contentRevisionId &&
    view.blockId === request.blockId &&
    view.charStart === request.charStart &&
    view.charEnd === request.charEnd &&
    view.quote === request.quote
  )
}

export type AgentContextState = {
  selection: AgentContextSelection
  preview: LearningContextPreview | null
  loading: boolean
  /** 预览失败（目标/单元被删、正文不可定位）或"预览已过期"的说明。 */
  error: string | null
  /** 最近一次发送因上下文变化被拒（409 STALE_CONTEXT），需要用户重看。 */
  stale: boolean
}

/**
 * 保存笔记的**服务端事实**。按钮能不能点、状态行说什么都只读它。
 *
 * 旧形状是 `savedNoteId` + `linkPending` + `error` 三个散字段：笔记一写入就把
 * `savedNoteId` 写上，于是「关联失败」与「已保存」共用一个状态，按钮文案说
 * 「重试关联目标」却被同一条 id 禁用了（D-04）。现在只有「笔记已建且目标已关联」
 * 才叫 `saved`；`link_pending` / `conflict` / `failed` 各自带着自己的说明，
 * 并且都可以再点一次。
 */
export type AgentNoteSaveState =
  | { status: 'editing' }
  | { status: 'saving' }
  | { status: 'link_pending'; noteId: string; revision: number | null; message: string }
  | { status: 'saved'; noteId: string; revision: number | null }
  | { status: 'conflict'; noteId: string; revision: number | null; message: string }
  | { status: 'failed'; message: string }

export type AgentNoteDraft = {
  runId: string
  /** 稳定的笔记标识：重放不会产生第二条笔记。 */
  noteId: string
  title: string
  body: string
  goalId: string | null
  save: AgentNoteSaveState
}

/** 被订阅的运行状态（不含草稿，理由见文件头）。 */
export type AgentSessionSnapshot = {
  /** 在途 `POST /agent/runs`。 */
  sending: boolean
  /** 当前 run 的最近一次快照；没有 run（或已按 W-1 丢弃）时为 `null`。 */
  run: RunTrackerSnapshot | null
  /** 用户可见的运行错误（已翻译成中文）；中止引起的错误不显示。 */
  error: string | null
  /** 当前对话标识（服务端创建，本地只做记忆）。 */
  conversationId: string | null
  /** 正在从服务端恢复对话。 */
  restoring: boolean
  /** 对话消息（服务端事实的投影；刷新后据此重绘）。 */
  messages: AgentMessage[]
  /** 恢复/读取失败时的说明（不是"没有对话"）。 */
  transcriptError: string | null
  /** 用户显式选择的学习上下文 + 预览（= 实际发送内容）。 */
  context: AgentContextState
  /** 保存笔记的草稿（预览/编辑/确认后的目标）。 */
  note: AgentNoteDraft | null
  /** CONVERSATION_BUSY 时仍活动的 run：面板据此提供"停止那次运行"。 */
  blockedRunId: string | null
  /** 当前由「请教练看这次作答」发起的 run 判定依据；普通对话或终态后为 null。 */
  activeReviewBasis: CoachReviewBasis | null
  /** 教学模式：先诊后教 / 直接拆解 / 直接考我。 */
  teachingMode: TeachingMode
  preferCoachFollowUp: boolean
  /**
   * 本对话中由实时 `artifact_ready`、历史消息 refs 或
   * `GET /api/conversations/:id/artifacts` 窄投影恢复的 OpenUI 卡片标识
   * （按出现顺序、已去重）。只属于当前 conversation，换对话即清空。
   */
  artifactIds: string[]
  /** 线程模式下异步产出但用户尚未在中央查看的 OpenUI 卡片标识（用于非抢焦提醒）。 */
  pendingArtifactIds: string[]
  /**
   * 当前 run 里涉及的动作，按**服务端事实**投影（提议事件 / 执行结果 / confirm-reject 响应）。
   *
   * 不做本地隐藏：已经处理过的动作仍然留在列表里并带上它的真实状态，面板不会
   * 靠「本端记账」把事实藏起来。没有服务端 `actionId` 的提议也在列表里，只是不可确认。
   */
  toolActions: ToolActionView[]
  /** 最近一次接受/拒绝**请求**的结果（网络不确定 / 被拒 / 处理中）；执行结果看 `toolActions`。 */
  actionFeedback: ToolActionFeedback | null
}

/** 接受/拒绝请求本身的结果（不是执行结果）。 */
export type ToolActionFeedback = {
  actionId: string
  status: 'working' | 'sent' | 'failed'
  /** 用户文案；`working` 时为 null。 */
  message: string | null
}

/**
 * 面板为什么被卸载。只有 `'panel-closed'` 走 W-1（停止跟踪 + 丢弃在途结果）；
 * `'navigation'` 是外层切到设置页，`'crash'` 是面板仍打开时渲染失败，二者都保留跟踪。
 */
export type AgentDetachReason = 'panel-closed' | 'navigation' | 'crash'

export type AgentSessionStore = {
  getSnapshot(): AgentSessionSnapshot
  subscribe(listener: () => void): () => void
  /** 当前线程（或非线程工作台）的内存草稿，跨面板卸载保留，不落盘。 */
  getDraft(): string
  setDraft(text: string): void
  /**
   * 草稿不进运行快照；输入、外部预填与线程切换都在这条通道通知。
   */
  subscribeDraft(listener: (text: string) => void): () => void
  /**
   * 用给定文本发一条 run。**只有它接受的那一次返回 `true`**（调用方据此清空输入框）。
   * 选择的学习上下文以最近一次成功预览的 stamp 一起发送。
   */
  send(text: string): Promise<boolean>
  /** 用户点“停止”：先停本地轮询，再显式取消服务端 run（两步都不省）。 */
  stop(): Promise<void>
  /** 从服务端恢复上次的对话与 run（应用启动/面板重新挂载时调用，幂等）。 */
  recover(): Promise<void>
  /** 显式「新对话」：换一条 conversationId，历史隔离。 */
  newConversation(): void
  clearThreadConversation(): void
  setPreferCoachFollowUp(enabled: boolean): void
  /** 改变教学模式（先诊后教 / 直接拆解 / 直接考我）。 */
  setTeachingMode(mode: TeachingMode): void
  /**
   * 接受/拒绝一个等待确认的工具提议（`awaiting_confirmation`）。
   *
   * 只发用户明确的那一次请求：成功就把该提议从列表里去掉，失败留下可读原因，
   * 不静默重试、也不自己替用户确认。
   */
  confirmToolAction(actionId: string): Promise<boolean>
  rejectToolAction(actionId: string): Promise<boolean>
  /** 基于已保存作答记录手动请求教练点评，并返回带结构化错误分类的启动回执。 */
  startCoachReview(input: RequestCoachReviewInput): Promise<CoachReviewStartResult>
  /**
   * 真正发起「解释这一步」（#390）：忙碌前置 → 请求 → 接管新 run → 回读。
   * 是否「已发起」只由回读投影的 `explainRunId` 给出，这里不写本地事实。
   */
  startCoachExplain(threadId: string, recommendationId: string): Promise<CoachExplainStartResult>
  /** 本地同步更新已加载消息里的建议状态（接受成功或过期冲突后避免界面闪烁）。 */
  updateRecommendationStatus(recommendationId: string, status: CoachRecommendationStatus): void
  /** 重新读取当前对话消息（含持久化建议）。 */
  refreshTranscript(): Promise<void>
  /** 用户改变学习上下文选择：重新预览（同一份解析函数，所见即所发）。 */
  setContext(selection: AgentContextSelection): Promise<void>
  /**
   * Send one question with a confirmed reading selection (#831).
   *
   * Previews the same selection through the server first (so the verified
   * fragment and stamp are what the run echoes), then sends the question once.
   * A refusal leaves the panel message and sends nothing, and a confirmation
   * whose object or scope changed before its preview resolves is never sent.
   */
  askSelection(selection: ReadingSelectionRequest, input: string): Promise<AskSelectionResult>
  /**
   * 对草稿里选中的一步请求局部提示（V4 A12）。
   *
   * 只把 `stepText` 和用户问题写进消息正文，**不携带**当前目标/资料/线程/
   * 笔记上下文；整份私有草稿不会自动发出。请求走一个干净对话（不带既有
   * `conversationId`，服务端新建时的历史为空），不接管面板当前对话/线程绑定，
   * 也不把提示写进被绑定的学习线程；模型不可用时沿用既有的显式失败。
   *
   * 回复、错误与停止入口经 {@link subscribeDraftHint} 的独立通道回到面板；
   * 共享的 `sending` / `error` / `activeReviewBasis` / 当前对话一概不动。
   */
  askDraftStep(input: AskDraftStepInput): Promise<AskDraftStepResult>
  /**
   * 订阅局部提示的隔离运行状态（与面板运行快照分开的通道）。
   *
   * 面板重挂载（例如保存草稿修订）后仍能读到同一次提示的回复/错误，
   * 不会留下只有服务端知道、界面上没有入口的孤儿 run。
   */
  subscribeDraftHint(listener: () => void): () => void
  /** 隔离提示运行的最近快照；还没发起过时为 `idle`。 */
  getDraftHint(): DraftHintSnapshot
  /**
   * 停止还在生成的隔离提示：只在运行中有效。
   *
   * 取消请求没有送达时返回可读失败，不把「点了停止」说成「它已停下」。
   */
  stopDraftHint(): Promise<DraftHintStopResult>
  /**
   * Drop the pending reading selection preview (#832) without sending.
   * Called when the displayed reading, its revision, the selected position or
   * the bound Agent scope changes, so a late preview can neither restore the
   * old selection nor ride the next message. With `expected`, only that
   * selection's pending preview is dropped (another pane's preview stays).
   */
  invalidateSelectionPreview(expected?: ReadingSelectionRequest): void
  quoteSubmission(ref: SubmissionRef & { threadId: string }): Promise<void>
  removeSubmissionRef(): Promise<void>
  /** 绑定到指定学习线程及其专属对话与上下文预览。 */
  bindStudyThread(params: {
    studyThreadId: string
    conversationId: string | null
    forceRefresh?: boolean
  }): Promise<void>
  /**
   * 今天（无线程绑定）默认进入全局学习导航：选择只标记 `scope: 'global'`
   * 并预览同一份全局事实，不携带旧线程、目标或资料选择。
   * 已有显式目标/单元选择时保持用户选择不动。
   */
  enterGlobalScope(): Promise<void>
  /** 注册发送前置同步钩子（例如在发送前串行保存草稿并刷新线程 stamp）。 */
  setBeforeSendHook(hook: (() => Promise<void>) | null): () => void
  /** 标记线程内的异步 OpenUI 图解通知已读。 */
  markArtifactsViewed(): void
  /** 409 STALE_CONTEXT 后由用户显式确认：重取预览并解除发送阻止。 */
  confirmContext(): Promise<void>
  /**
   * 409 CONVERSATION_BUSY 的出路：取消阻塞的那条 run（它的 id 来自 409 响应）。
   * 没有这个动作时，卡住的 run 会让用户只能换对话，而旧对话一直不可用。
   */
  stopBlockedRun(): Promise<boolean>
  /** 保存笔记：先建笔记（幂等 noteId），再关联目标（集合语义）。 */
  openNoteDraft(message: AgentMessage): void
  updateNoteDraft(patch: { title?: string; body?: string }): void
  saveNote(): Promise<void>
  closeNoteDraft(): void
  /**
   * 学习线程绑定跟随路由：`keepStudyThreadId` 是当前路由上的线程（不在线程页为 `null`）。
   * 绑定的线程与路由不一致时立即解绑，避免离开线程后仍把旧线程当成发送上下文。
   */
  releaseStudyThread(keepStudyThreadId: string | null): void
  /**
   * 面板**卸载**时调用：只解绑「就是这一条」的线程绑定。
   *
   * 与 `releaseStudyThread` 的差别在判据方向：卸载时路由上已经没有这条线程了，
   * 所以不能拿“当前路由”当保留项；但也只能在绑定仍然属于自己时解绑——切线程时
   * 新线程的后挂绑定不能被上一任的清理误清（D-32）。
   *
   * 例外：这个线程的 run 还在跑（`sending` / 未终态）时保留绑定。绑定是它在面板
   * 重新挂回时的唯一身份——被撤掉后 `bindStudyThread` 会走「换线程」的全重置路径，
   * 把正在跟踪的 run 一并丢掉并停轮询。这条例外不是放宽解绑，而是“卸载不丢掉
   * 活着的 owner”。
   */
  releaseStudyThreadBinding(studyThreadId: string | null): void
  /**
   * 面板卸载时调用；关闭由 `reason` 决定是否停止跟踪。
   *
   * - `'panel-closed'` 停止本地跟踪；不取消服务端 run（取消必须由用户明确点“停止”）；
   * - `'navigation'` 与 `'crash'` 保留跟踪，分别用于设置导航与仍打开的面板渲染失败。
   */
  detach(reason: AgentDetachReason): void
  /** 测试用：丢弃全部会话状态（不请求服务端）。 */
  reset(): void
}

/** 草稿刚打开、还没写过服务端。 */
const NOTE_SAVE_EDITING: AgentNoteSaveState = { status: 'editing' }

const EMPTY_CONTEXT: AgentContextState = {
  selection: EMPTY_CONTEXT_SELECTION,
  preview: null,
  loading: false,
  error: null,
  stale: false,
}

const COACH_FOLLOW_UP_KEY = 'zhifan.coach-follow-up:v1'

function centralWorkbenchForThread(threadId: string) {
  return (
    threadWorkbenchBridge.getCentralWorkbench(threadId) ?? {
      threadId,
      tab: 'source' as const,
      artifact: null,
    }
  )
}

function readCoachFollowUpPreference(): boolean {
  try {
    return globalThis.localStorage?.getItem(COACH_FOLLOW_UP_KEY) === 'true'
  } catch {
    return false
  }
}

function emptySnapshot(preferCoachFollowUp = readCoachFollowUpPreference()): AgentSessionSnapshot {
  return {
    sending: false,
    run: null,
    error: null,
    conversationId: null,
    restoring: false,
    messages: [],
    transcriptError: null,
    context: EMPTY_CONTEXT,
    note: null,
    blockedRunId: null,
    activeReviewBasis: null,
    teachingMode: DEFAULT_TEACHING_MODE,
    preferCoachFollowUp,
    artifactIds: [],
    pendingArtifactIds: [],
    toolActions: [],
    actionFeedback: null,
  }
}

/**
 * 服务端英文 message 不是用户文案；把可机读的 reason 翻成能据此行动的一句。
 * 文案所有者是 `lib/model-guidance.ts`（和面板/工作台同一份），这里只加「这次
 * 请求没有开始」这个语境。
 */
function describeModelNotConfigured(reason: string | null): string | null {
  const guidance = modelGuidance(reason)
  if (guidance.reason === 'unknown') return null
  return `这次请求没有开始：${guidance.title}。${guidance.detail}`
}

function describeRunError(reason: unknown): string {
  if (reason instanceof AgentApiError) {
    if (reason.code === 'MODEL_NOT_CONFIGURED') {
      return (
        describeModelNotConfigured(reason.reason)
        ?? '模型尚未配置：服务端没有可用的运行时、模型路由或凭证。'
      )
    }
    if (reason.code === 'SOURCE_UNAVAILABLE') {
      return 'Agent 服务暂不可用（本地服务未就绪），这次请求没有开始。'
    }
    if (reason.code === 'STALE_CONTEXT') {
      return '选择的学习目标或材料已经变化，这次请求没有发送。已重新载入将要发送的内容，请确认后再发送。'
    }
    if (reason.code === 'TRANSCRIPT_PERSIST_FAILED') {
      return '这次回复没有完整保存到对话记录，运行已标记为失败；可以重新发送这一问。'
    }
    if (reason.code === 'CONVERSATION_BUSY') {
      return '这次对话还有一条回复在生成：先停止它，或点「新对话」再问。'
    }
    if (reason.code === 'EMPTY_RESPONSE') {
      return '模型这次没有返回任何内容，这次运行没有完成；可以直接重新发送这一问。'
    }
  }
  return reason instanceof Error && reason.message ? reason.message : '请求失败，请稍后重试'
}

/** 从 run 事件里累计已收到的逐字回复（等待期间显示与最终回复投影共用一次实现）。 */
export function runEventText(events: readonly AgentEvent[]): string {
  let text = ''
  for (const event of events) {
    if (event.type !== 'text_delta') continue
    const chunk = event.payload.text
    if (typeof chunk === 'string') text += chunk
  }
  return text
}

type SessionMemory = {
  conversationId: string | null
  runId: string | null
  /** Identifiers only: the preview text and its stamp are never persisted. */
  selection: AgentContextSelection
}

/**
 * 进入学习线程前的非线程工作台现场（今天/工作台的对话与工件）。
 *
 * 线程有自己的对话与服务端记录；离开线程时不能把线程历史当成今天的历史，
 * 也不该因此把用户进入线程前的工作台对话一起清掉。这里只保存离开线程后要
 * 回到的那一份**非线程**现场，线程自己的东西回到线程时由服务端恢复。
 */
type WorkingScopeSnapshot = {
  conversationId: string | null
  messages: AgentSessionSnapshot['messages']
  transcriptError: string | null
  artifactIds: string[]
  teachingMode: AgentSessionSnapshot['teachingMode']
  memory: SessionMemory
}

function readSessionMemory(): SessionMemory {
  const empty: SessionMemory = {
    conversationId: null,
    runId: null,
    selection: EMPTY_CONTEXT_SELECTION,
  }
  try {
    const raw = globalThis.localStorage?.getItem(AGENT_SESSION_STORAGE_KEY)
    if (!raw) return empty
    const parsed: unknown = JSON.parse(raw)
    const record = (parsed && typeof parsed === 'object' ? parsed : {}) as Record<string, unknown>
    const nested = (record.selection && typeof record.selection === 'object'
      ? record.selection
      : {}) as Record<string, unknown>
    const id = (value: unknown): string | null =>
      typeof value === 'string' && value ? value : null
    return {
      conversationId: id(record.conversationId),
      runId: id(record.runId),
      selection: {
        goalId: id(nested.goalId),
        documentId: id(nested.documentId),
        learningUnitId: id(nested.learningUnitId),
        ...(id(nested.studyThreadId) ? { studyThreadId: id(nested.studyThreadId) } : {}),
        ...(nested.scope === 'global' ? { scope: 'global' as const } : {}),
      },
    }
  } catch {
    return empty
  }
}

/** Drop a remembered run id without touching the conversation or selection. */
function forgetRun(conversationId: string, selection: AgentContextSelection): void {
  writeSessionMemory({ conversationId, runId: null, selection })
}

function writeSessionMemory(memory: SessionMemory): void {
  try {
    if (!memory.conversationId) {
      globalThis.localStorage?.removeItem(AGENT_SESSION_STORAGE_KEY)
      return
    }
    globalThis.localStorage?.setItem(
      AGENT_SESSION_STORAGE_KEY,
      JSON.stringify({
        conversationId: memory.conversationId,
        runId: memory.runId,
        selection: { ...memory.selection, submissionRef: undefined, selection: undefined },
      }),
    )
  } catch {
    // Storage can be unavailable (private mode); the session still works, it just
    // cannot be resumed after a refresh.
  }
}

function messageState(refs: Record<string, unknown>[]): string | null {
  for (const ref of refs) {
    if (ref?.kind === 'agent_run' && typeof ref.state === 'string') return ref.state
  }
  return null
}

/**
 * A transcript message is "unfinished" unless a completed run produced it.
 * `null` (no run ref) is treated as unknown, never as completed.
 */
export function isFinishedMessage(message: AgentMessage): boolean {
  return message.role === 'user' || messageState(message.refs) === 'completed'
}

export function messageStateLabel(message: AgentMessage): string | null {
  if (message.role !== 'assistant') return null
  const state = messageState(message.refs)
  if (state === 'completed') return null
  if (state === 'cancelled') return '没有完成（已取消）'
  if (state === 'interrupted') return '没有完成（运行中断）'
  if (state === 'failed') return '没有完成（生成失败）'
  return '完成状态未知'
}

/** 一条消息里可能出现的卡片引用种类（兼容旧消息形状）。 */
const ARTIFACT_REF_KINDS = new Set(['artifact', 'openui'])

export function artifactIdFromRef(ref: Record<string, unknown>): string | null {
  if (typeof ref.artifactId === 'string' && ref.artifactId.trim()) {
    return ref.artifactId.trim()
  }
  // 迁移前/其他写入路径可能写成 { kind: 'openui', id: 'art_x' }。
  if (
    typeof ref.kind === 'string' &&
    ARTIFACT_REF_KINDS.has(ref.kind) &&
    typeof ref.id === 'string' &&
    ref.id.trim()
  ) {
    return ref.id.trim()
  }
  return null
}

/** 从服务端消息恢复当前对话的卡片标识；旧消息没有 ref / 没有卡片时返回空数组。 */
function extractArtifactIdsFromMessages(messages: readonly AgentMessage[]): string[] {
  const ids: string[] = []
  const seen = new Set<string>()
  for (const message of messages) {
    for (const ref of message.refs) {
      if (!ref || typeof ref !== 'object') continue
      const id = artifactIdFromRef(ref)
      if (id && !seen.has(id)) {
        seen.add(id)
        ids.push(id)
      }
    }
  }
  return ids
}

/** 顺序保留的去重合并：实时事件先到、历史恢复后到时不会产生第二条。 */
function mergeArtifactIds(existing: readonly string[], incoming: readonly string[]): string[] {
  const merged = [...existing]
  const seen = new Set(existing)
  for (const id of incoming) {
    if (seen.has(id)) continue
    seen.add(id)
    merged.push(id)
  }
  return merged
}

function noteIdForRun(runId: string): string {
  // Deterministic: the note owner replays this id instead of creating a second
  // note when a save is retried or the response was lost.
  return `note-from-run-${runId}`
}

const NOTE_TITLE_GREETING_PREFIX_RE =
  /^(?:你好|您好|好的|好呀|当然|没问题|明白|收到|很乐意|可以|我们来|我来帮你|下面(?:我们)?(?:来看|是|为你)|以下(?:是|为))[，,。！!：:\s]*/

const NOTE_TITLE_DISCLAIMER_SENTENCE_RE =
  /^(?:[（(]\s*)?(?:(?:注|说明|提示|注意)[：:\s]*)?(?:这是(?:一道|一个|一份)?(?:来自|基于)?(?:一般|通用|常识)知识的[^。！？!\n]*|[^。！？!\n]*(?:并非|不是|不)来自(?:你|用户)?(?:上传的)?(?:资料|文档|材料)[^。！？!\n]*|[^。！？!\n]*未在(?:你|用户)?(?:上传的)?(?:资料|文档|材料)中找到[^。！？!\n]*)(?:[。！？!][）)]?|[）)]|$)\s*/

function stripNoteTitlePrefixes(line: string): string {
  let current = line.trim()
  while (current) {
    const next = current
      .replace(NOTE_TITLE_DISCLAIMER_SENTENCE_RE, '')
      .replace(NOTE_TITLE_GREETING_PREFIX_RE, '')
      .trim()
    if (next === current) break
    current = next
  }
  return current
}

function cleanNoteTitleLine(content: string): string {
  const lines = content
    .split(/\r?\n/)
    .map((line) =>
      line
        .replace(/^\s*(?:#{1,6}\s+|>\s+|[-*+]\s+|\d+[.)、]\s+)/, '')
        .replace(/\*\*(.+?)\*\*/g, '$1')
        .replace(/__(.+?)__/g, '$1')
        .replace(/`([^`]+)`/g, '$1')
        .trim(),
    )
    .filter(Boolean)

  for (const line of lines) {
    const stripped = stripNoteTitlePrefixes(line)
    if (stripped) {
      return stripped.length > 28 ? `${stripped.slice(0, 28)}…` : stripped
    }
  }
  const fallback = lines[0] ?? ''
  return fallback.length > 28 ? `${fallback.slice(0, 28)}…` : fallback
}

function defaultNoteTitle(message: AgentMessage, goalName: string | null, unitTitle: string | null): string {
  const topic = goalName || unitTitle
  const hint = cleanNoteTitleLine(message.content)
  if (topic && hint) return `${topic} · ${hint}`
  if (topic) return `学习笔记：${topic}`
  return hint || '学习笔记'
}

function defaultNoteBody(message: AgentMessage): { body: string; goalId: string | null } {
  const ref = message.refs.find((item) => item?.kind === 'agent_run') ?? {}
  const goalId = typeof ref.goalId === 'string' ? ref.goalId : null
  const goalName = typeof ref.goalName === 'string' ? ref.goalName : null
  const documentTitle = typeof ref.documentTitle === 'string' ? ref.documentTitle : null
  const unitTitle = typeof ref.unitTitle === 'string' ? ref.unitTitle : null
  const source: string[] = []
  if (documentTitle) source.push(`资料「${documentTitle}」`)
  if (unitTitle) source.push(`学习单元「${unitTitle}」`)
  const footer: string[] = []
  if (source.length) footer.push(`来源：${source.join(' · ')}`)
  if (goalName) footer.push(`学习目标：${goalName}`)
  const trimmed = message.content.trim()
  if (!footer.length) return { body: `${trimmed}\n`, goalId }
  return { body: `${trimmed}\n\n---\n${footer.join('\n')}\n`, goalId }
}

function isNotesCode(reason: unknown, code: string): boolean {
  return reason instanceof NotesApiError && reason.code === code
}

/**
 * 全局导航范围的选择规范化：带目标/资料/线程/提交或选段时 `scope` 让位给
 * 显式选择；纯全局范围保留 `scope`。预览、发送与界面作用域校验共用这一条。
 */
export function normalizeAgentContextSelection(
  selection: AgentContextSelection,
): AgentContextSelection {
  if (selection.scope !== 'global') return selection
  const explicit = Boolean(
    selection.goalId ||
      selection.documentId ||
      selection.learningUnitId ||
      selection.studyThreadId ||
      selection.submissionRef ||
      selection.selection,
  )
  if (!explicit) return selection
  const next = { ...selection }
  delete next.scope
  return next
}

/**
 * 阅读选段预览的作用域身份：按规范化后的目标/资料/线程/引用比较；
 * 全局导航范围在确认选段时会规范化让位，所以预览身份不拿 `scope` 当切换。
 */
export function normalizedSelectionScopeKey(
  selection: AgentContextSelection,
): string {
  return selectionScopeKey({
    ...normalizeAgentContextSelection(selection),
    scope: undefined,
  })
}

export function createAgentSessionStore(): AgentSessionStore {
  const listeners = new Set<() => void>()
  const draftListeners = new Set<(text: string) => void>()
  let state: AgentSessionSnapshot = emptySnapshot()
  /** 进入线程前的非线程现场；只在离开线程时用来回到今天。 */
  let workingScope: WorkingScopeSnapshot | null = null
  const drafts = new Map<string | null, string>()
  const draftScope = () => state.context.selection.studyThreadId ?? null
  const getDraft = () => drafts.get(draftScope()) ?? ''
  function notifyDraft(): void {
    const text = getDraft()
    for (const listener of draftListeners) listener(text)
  }
  let beforeSendHook: (() => Promise<void>) | null = null
  let tracker: AgentRunTracker | null = null
  let unsubscribeTracker: (() => void) | null = null
  let inFlight: AbortController | null = null
  let previewAbort: AbortController | null = null
  /** 预览代次：新的选择/解绑都 +1，迟到的预览不得写回旧选择。 */
  let previewTicket = 0
  /** 一次性选段预览之前的作用域（保留 `scope: 'global'`），清理时只回滚本次选段。 */
  let selectionPreviewBase: AgentContextSelection | null = null
  /**
   * 丢弃代次：`detach('panel-closed')` 与 `reset()` 会 +1，之后任何在途
   * `createRun` 的结果都不得生效（W-1：关闭面板不留下没有 owner 的 tracker）。
   */
  let generation = 0
  /** 恢复只能发生一次（StrictMode 双执行不会产生两条 tracker / 两次列表）。 */
  let recovery: Promise<void> | null = null

  /**
   * 隔离提示的独立状态（V4 A12）：不进 `state`，所以换对话/切线程/关面板的
   * `emptySnapshot()` 都不会把它抹掉；回复仍能在面板重挂载后看到。
   */
  const hintListeners = new Set<() => void>()
  let hintState: DraftHintSnapshot = { status: 'idle' }
  let hintTracker: AgentRunTracker | null = null
  let unsubscribeHintTracker: (() => void) | null = null
  /** 在途的提示 `POST /agent/runs`：发送期停止时中止客户端请求，不留无入口的等待。 */
  let hintAbort: AbortController | null = null
  /** 提示代次：每次发起、停止与 `reset()` 都 +1，迟到的结果不得写回。 */
  let hintEpoch = 0

  function emitHint(): void {
    for (const listener of hintListeners) listener()
  }

  function patchHint(next: DraftHintSnapshot): void {
    hintState = next
    emitHint()
  }

  function stopHintTracker(): void {
    hintTracker?.stop()
    unsubscribeHintTracker?.()
    unsubscribeHintTracker = null
    hintTracker = null
  }

  /** 还有一条提示在途（发送中/运行中/取回回复中）：不得再发下一条。 */
  function hintBlocksNext(): boolean {
    return (
      hintState.status === 'sending' ||
      hintState.status === 'running' ||
      hintState.status === 'reading'
    )
  }

  function hintRevision(noteRevision: number | undefined): { noteRevision?: number } {
    return noteRevision === undefined ? {} : { noteRevision }
  }

  function emit(): void {
    for (const listener of listeners) listener()
  }

  const clearedThreadMessages = new Map<string, number>()

  function patch(partial: Partial<AgentSessionSnapshot>): void {
    const previousScope = draftScope()
    state = { ...state, ...partial }
    if (previousScope !== draftScope()) notifyDraft()
    if (partial.messages && state.conversationId) {
      const clearedThrough = clearedThreadMessages.get(state.conversationId)
      if (clearedThrough !== undefined) {
        state.messages = partial.messages.filter((message) => message.seq > clearedThrough)
      }
    }
    emit()
  }

  function remember(selection: AgentContextSelection = state.context.selection): void {
    writeSessionMemory({
      conversationId: state.conversationId,
      runId: state.run?.runId ?? null,
      selection,
    })
  }

  /**
   * 把当前生效的节奏写回**当前作用域**（线程优先，其次对话）。
   *
   * 还没有作用域时是 no-op：全新对话的即时选择不属于任何名字，写成全局值就是
   * 「用一个无主的默认值覆盖别的对话」。
   */
  function persistTeachingMode(): void {
    writeTeachingMode(
      {
        studyThreadId: state.context.selection.studyThreadId ?? null,
        conversationId: state.conversationId,
      },
      state.teachingMode,
    )
  }

  /**
   * 当前作用域里，用户是否已经**显式**改过节奏。
   *
   * 用途有两个，都只有一个方向：不给别的上下文做主。
   * - 异步的 `recover()` 晚于用户点击落地时，不能用「这个对话上次的值」把刚刚
   *   显式选的那个模式盖掉；
   * - 「新对话」只在用户这次显式选过时把实时选择带过去；从存储读来的上一个对话
   *   的偏好不跟到新对话（新对话没有自己的选择，就回到产品默认）。
   *
   * 它不是持久状态：换作用域（切线程/新对话/reset）就清空。
   */
  let modeChosenInScope = false

  /**
   * confirm / reject 的**响应事实**，按 actionId 记录。
   *
   * 它不是「本端记账后隐藏」：投影时只用来标状态（已确认待执行 / 已拒绝 /
   * 不确定），动作仍留在列表里。执行结果（applied/failed）永远以 run 事件为准。
   */
  const actionOutcomes = new Map<string, ToolActionOutcome>()
  /**
   * 正在处理的那一次请求。一次只处理一项，避免连点发出两次确认；
   * 同时它是一个**身份令牌**：请求返回时若已换了对象/作用域，旧结果一律丢弃。
   */
  let actionInFlight: { actionId: string; runId: string; conversationId: string } | null = null

  function stopTracker(): void {
    tracker?.stop()
    unsubscribeTracker?.()
    unsubscribeTracker = null
    tracker = null
  }

  /**
   * 解绑当前学习线程。两个入口（跟随路由、面板卸载）用同一份实现，
   * 判据不同但副作用只有这一份。
   */
  function unbindStudyThread(): void {
    // 解绑是一次作用域切换：旧线程的在途预览、发送、恢复、笔记保存都失去了
    // 归属，代次 +1 后它们晚到也不得写回新上下文（未完成请求晚返回）。
    generation += 1
    inFlight?.abort()
    inFlight = null
    actionInFlight = null
    actionOutcomes.clear()
    stopTracker()
    previewAbort?.abort()
    previewAbort = null
    previewTicket += 1
    modeChosenInScope = false
    const releasedSelection: AgentContextSelection = {
      goalId: null,
      documentId: null,
      learningUnitId: null,
      studyThreadId: null,
    }
    const restored = workingScope
    workingScope = null
    patch({
      ...emptySnapshot(state.preferCoachFollowUp),
      // 会话/对话/工件/运行都属于刚离开的线程：留在今天会把旧线程历史带进
      // 全局导航。服务端记录不动，回到线程时由 bindStudyThread 恢复。
      // 进入线程前的工作台对话（若有）回到今天，不是线程历史。
      conversationId: restored?.conversationId ?? null,
      messages: restored?.messages ?? [],
      transcriptError: restored?.transcriptError ?? null,
      artifactIds: restored?.artifactIds ?? [],
      teachingMode: restored?.teachingMode ?? resolveTeachingMode({}),
      context: { ...EMPTY_CONTEXT, selection: releasedSelection },
    })
    if (restored) {
      writeSessionMemory({
        conversationId: restored.memory.conversationId,
        runId: restored.memory.runId,
        selection: releasedSelection,
      })
    } else {
      remember(releasedSelection)
    }
  }

  function discard(): void {
    // W-1：停轮询、中止在途 createRun、丢弃结果，并且不留下"看起来还在跑"的快照。
    generation += 1
    inFlight?.abort()
    inFlight = null
    actionInFlight = null
    actionOutcomes.clear()
    stopTracker()
    patch({
      sending: false,
      run: null,
      activeReviewBasis: null,
      toolActions: [],
      actionFeedback: null,
      // 在途的笔记保存会因代次变化被丢弃：不能把编辑器永久留在「保存中…」。
      ...(state.note?.save.status === 'saving'
        ? { note: { ...state.note, save: NOTE_SAVE_EDITING } }
        : {}),
    })
  }

  /**
   * Drop one attempted reading selection and the preview that came with it.
   *
   * Only acts when the snapshot still holds this attempt: a newer context or
   * selection that replaced it is never rewritten by an older attempt.
   */
  async function releaseAttemptedSelection(
    selection: ReadingSelectionRequest,
    baseOverride?: AgentContextSelection,
  ): Promise<void> {
    const ownsSelection = sameReadingSelection(state.context.selection.selection, selection)
    const ownsPreview = selectionPreviewMatches(state.context.preview?.selection, selection)
    if (!ownsSelection && !ownsPreview) return
    const base = stripReadingSelection(
      baseOverride ?? selectionPreviewBase ?? state.context.selection,
    )
    if (hasPersistentContext(base)) {
      await runPreview(base)
      return
    }
    selectionPreviewBase = null
    patch({
      context: {
        selection: base,
        preview: null,
        loading: false,
        error: state.context.error,
        stale: false,
      },
    })
  }

  function runActive(): boolean {
    return state.run !== null && !TERMINAL_RUN_STATES.has(state.run.state)
  }

  async function adoptRun(runId: string, initialRun: RunView | null, ticket: number): Promise<void> {
    stopTracker()
    const openedArtifacts = new Set<string>()
    const autoOpened = new Set<string>()
    const next = new AgentRunTracker(AGENT_RUN_SOURCE, runId, initialRun)
    tracker = next
    unsubscribeTracker = next.subscribe((snapshot) => {
      if (ticket !== generation) return
      const newlyReady: string[] = []
      for (const event of snapshot.events) {
        if (event.type !== 'artifact_ready') continue
        const artifactId = event.payload?.artifactId
        if (typeof artifactId !== 'string' || !artifactId.trim()) continue
        const id = artifactId.trim()
        if (openedArtifacts.has(id)) continue
        openedArtifacts.add(id)
        const payload = event.payload ?? {}
        const rendererKind =
          typeof payload.rendererKind === 'string' ? payload.rendererKind : null
        const artifactKind = typeof payload.kind === 'string' ? payload.kind : null
        const revision =
          typeof payload.revision === 'number' ? payload.revision : null
        const presentation = payload.presentation
        const selectedPresentation =
          typeof presentation === 'object' && presentation !== null
        const ref = artifactContentRef({
          artifactId: id,
          artifactKind,
          rendererKind,
          revision,
        })
        const explainerPresentation =
          rendererKind === 'interactive_html' || artifactKind === 'interactive_html'
        if (!state.context.selection.studyThreadId || selectedPresentation || explainerPresentation) {
          openContent(ref)
          autoOpened.add(id)
        }
        if (!state.artifactIds.includes(id) && !newlyReady.includes(id)) {
          newlyReady.push(id)
        }
      }
      const inThread = Boolean(state.context.selection.studyThreadId)
      const isTerminal = TERMINAL_RUN_STATES.has(snapshot.state)
      const pendingReady = inThread ? newlyReady.filter((id) => !autoOpened.has(id)) : []
      patch({
        run: snapshot,
        ...(isTerminal ? { activeReviewBasis: null } : {}),
        // 每次轮询重新投影：状态变化（applied/failed）来自事件本身，不靠本地记账。
        toolActions: projectToolActions(snapshot.events, actionOutcomes),
        ...(newlyReady.length > 0
          ? {
              artifactIds: [...state.artifactIds, ...newlyReady],
              ...(pendingReady.length > 0
                ? { pendingArtifactIds: mergeArtifactIds(state.pendingArtifactIds, pendingReady) }
                : {}),
            }
          : {}),
      })
      if (isTerminal) {
        remember()
        void refreshTranscript()
      }
    })
    next.start()
  }

  /**
   * 跟踪一条隔离的草稿提示 run：只写独立的 hint 通道。
   *
   * 它不碰 `state`（当前对话/消息/`sending`/`error`/`activeReviewBasis`），
   * 所以既不会把提示写进面板当前对话，也不会在面板换作用域时丢掉回复。
   */
  function adoptHintRun(
    run: RunView,
    noteId: string,
    epoch: number,
    noteRevision?: number,
  ): void {
    stopHintTracker()
    let settled = false
    const revisionField = hintRevision(noteRevision)
    const next = new AgentRunTracker(AGENT_RUN_SOURCE, run.runId, run)
    hintTracker = next
    unsubscribeHintTracker = next.subscribe((snapshot) => {
      if (epoch !== hintEpoch || settled) return
      if (!TERMINAL_RUN_STATES.has(snapshot.state)) {
        patchHint({
          status: 'running',
          noteId,
          ...revisionField,
          runId: run.runId,
          conversationId: run.conversationId,
          runState: snapshot.state,
          text: runEventText(snapshot.events),
          pollError: snapshot.error,
        })
        return
      }
      settled = true
      next.stop()
      if (snapshot.state === 'cancelled') {
        patchHint({
          status: 'stopped',
          noteId,
          ...revisionField,
          runId: run.runId,
          conversationId: run.conversationId,
          runState: snapshot.state,
        })
        return
      }
      if (snapshot.state === 'failed' || snapshot.state === 'interrupted') {
        patchHint({
          status: 'failed',
          noteId,
          ...revisionField,
          runId: run.runId,
          message:
            snapshot.run?.errorMessage?.trim() ||
            (snapshot.state === 'interrupted'
              ? '这次提示被中断了（超时或服务重启）；可以重新发送。'
              : '这次提示没有生成成功；可以重新发送。'),
        })
        return
      }
      // `completed`：回复与终态由服务端同一事务落盘，读回隔离对话的助手消息。
      patchHint({
        status: 'reading',
        noteId,
        ...revisionField,
        runId: run.runId,
        conversationId: run.conversationId,
      })
      void readHintReply({
        noteId,
        noteRevision,
        runId: run.runId,
        conversationId: run.conversationId,
        epoch,
      })
    })
    next.start()
  }

  async function readHintReply({
    noteId,
    noteRevision,
    runId,
    conversationId,
    epoch,
  }: {
    noteId: string
    noteRevision?: number
    runId: string
    conversationId: string
    epoch: number
  }): Promise<void> {
    const revisionField = hintRevision(noteRevision)
    try {
      const messages = await readAllMessages(conversationId)
      if (epoch !== hintEpoch) return
      const reply =
        [...messages]
          .reverse()
          .find((message) => message.role === 'assistant')
          ?.content.trim() ?? ''
      if (!reply) {
        patchHint({
          status: 'failed',
          noteId,
          ...revisionField,
          runId,
          message: '这次提示完成了，但没有取到回复内容；可以重新发送。',
        })
        return
      }
      patchHint({
        status: 'reply',
        noteId,
        ...revisionField,
        runId,
        conversationId,
        text: reply,
      })
    } catch (reason) {
      if (epoch !== hintEpoch) return
      patchHint({
        status: 'failed',
        noteId,
        ...revisionField,
        runId,
        message: `取回提示回复失败：${describeRunError(reason)}`,
      })
    }
  }

  async function readConversationArtifactIds(conversationId: string): Promise<string[]> {
    try {
      const refs = await listConversationArtifacts(conversationId)
      const ids: string[] = []
      const seen = new Set<string>()
      for (const ref of refs) {
        const id = typeof ref.artifactId === 'string' ? ref.artifactId.trim() : ''
        if (id && !seen.has(id)) {
          seen.add(id)
          ids.push(id)
        }
      }
      return ids
    } catch {
      // 窄投影是增强路径：它失败不能挡住消息本身和已有的 refs。
      return []
    }
  }

  async function readAllMessages(conversationId: string): Promise<AgentMessage[]> {
    const collected: AgentMessage[] = []
    let cursor = 0
    for (let page = 0; page < RESTORE_MAX_PAGES; page += 1) {
      const response = await listMessages(conversationId, { cursor, limit: RESTORE_PAGE_SIZE })
      collected.push(...response.messages)
      if (!response.hasMore) return collected
      // 游标不前进意味着服务端返回了同一页；再翻就是死循环。
      if (response.nextCursor <= cursor) return collected
      cursor = response.nextCursor
    }
    return collected
  }

  async function refreshTranscript(): Promise<void> {
    const conversationId = state.conversationId
    if (!conversationId) return
    const ticket = generation
    const stillCurrent = (): boolean =>
      ticket === generation && state.conversationId === conversationId
    try {
      const [messages, projected] = await Promise.all([
        readAllMessages(conversationId),
        readConversationArtifactIds(conversationId),
      ])
      if (!stillCurrent()) return
      patch({
        messages,
        transcriptError: null,
        // 三条来源合一：本次会话已知、消息自带 refs、旧库 run_events 窄投影。
        artifactIds: mergeArtifactIds(
          state.artifactIds,
          mergeArtifactIds(extractArtifactIdsFromMessages(messages), projected),
        ),
      })
    } catch (reason) {
      if (!stillCurrent()) return
      patch({
        transcriptError:
          reason instanceof AgentApiError && reason.code === 'RESOURCE_NOT_FOUND'
            ? '这个对话在本地服务里找不到了；可以点“新对话”重新开始。'
            : describeRunError(reason),
      })
    }
  }

  /** 用当前事件 + 响应事实重算动作列表（按钮/状态都读这一份）。 */
  function refreshToolActions(next?: Partial<AgentSessionSnapshot>): void {
    patch({
      ...next,
      toolActions: projectToolActions(state.run?.events ?? [], actionOutcomes),
    })
  }

  /**
   * 接受 / 拒绝一个等待确认的动作。
   *
   * 事实边界（这一层唯一重要的事）：
   * - confirm 的 HTTP 200 只证明「服务端收下了这次确认，授权已签发」→ `confirmed`；
   *   执行是否成功必须等 `tool_result`（applied / already_applied / failed）；
   * - reject 的 HTTP 200 必须回报 `status: rejected` 才算拒绝生效，否则按「不确定」说；
   * - 没有拿到 HTTP 响应（超时/连不上）→ 只说「不确定是否送达」，不重复发送；
   * - 本地不隐藏已经处理过的动作，面板读的是投影结果，不是本端记账。
   */
  async function handleToolAction(
    actionId: string,
    kind: 'confirm' | 'reject',
  ): Promise<boolean> {
    if (!actionId || actionInFlight) return false
    // 确认有副作用：作用域（哪次运行、哪段对话）是服务端核对的一等事实，
    // 缺了它就不发送——不能用一个「不知道针对谁」的确认去碰服务端。
    const runId = state.run?.runId ?? null
    const conversationId = state.conversationId
    if (!runId || !conversationId) {
      patch({
        actionFeedback: {
          actionId,
          status: 'failed',
          message: '这次对话或运行标识还没准备好，暂时不能确认；没有发送任何请求。',
        },
      })
      return false
    }
    const scope = { runId, conversationId }
    const ticket = { actionId, runId, conversationId }
    actionInFlight = ticket
    patch({ actionFeedback: { actionId, status: 'working', message: null } })

    /**
     * 请求返回时作用域是否还是发起时那一个。
     *
     * 换了运行/对话之后，这次响应讲的是已经不在屏幕上的那条提议：写入它会
     * 让新会话的卡片显示别人的结果。所以旧结果一律丢弃（不写 outcome、
     * 不写 feedback）。
     */
    function stale(): boolean {
      return (
        state.run?.runId !== ticket.runId || state.conversationId !== ticket.conversationId
      )
    }

    try {
      if (kind === 'confirm') {
        await requestConfirmAction(actionId, { scope })
        if (stale()) return false
        actionOutcomes.set(actionId, { status: 'confirmed' })
        refreshToolActions({
          actionFeedback: {
            actionId,
            status: 'sent',
            // 只宣布服务端确认过的事实：确认 ≠ 改动已落地，也不保证接下来一定会执行。
            message: '已确认，等待改动结果。结果会自动显示在这里。',
          },
        })
        return true
      }

      const result = await requestRejectAction(actionId, { reason: 'user', scope })
      if (stale()) return false
      const serverStatus = typeof result?.status === 'string' ? result.status : null
      if (serverStatus === 'rejected') {
        actionOutcomes.set(actionId, { status: 'rejected', serverStatus })
        refreshToolActions({
          actionFeedback: {
            actionId,
            status: 'sent',
            message: '已拒绝。这次不会改动你的内容。',
          },
        })
        return true
      }
      // 服务端回了响应但没有说 rejected：不替它宣布拒绝生效。
      actionOutcomes.set(actionId, { status: 'uncertain', serverStatus })
      refreshToolActions({
        actionFeedback: {
          actionId,
          status: 'failed',
          message: `服务端没有确认这次拒绝（返回状态 ${
            serverStatus ?? '未知'
          }）：请稍后看运行状态，不要重复操作。`,
        },
      })
      return false
    } catch (reason) {
      // 失败也一样：换了作用域就不再把这个原因挂到新会话上。
      if (stale()) return false
      if (isUndeliveredRequest(reason)) {
        actionOutcomes.set(actionId, { status: 'uncertain' })
        refreshToolActions({
          actionFeedback: { actionId, status: 'failed', message: UNDELIVERED_REQUEST_MESSAGE },
        })
      } else {
        // 拿到了响应（含 4xx/5xx）：服务端明确没接受，不算「不确定」。
        actionOutcomes.delete(actionId)
        refreshToolActions({
          actionFeedback: {
            actionId,
            status: 'failed',
            message: describeActionFailure(reason),
          },
        })
      }
      return false
    } finally {
      // 只清自己这一张令牌：新请求已经把 actionInFlight 换成自己的，不能被旧请求清掉。
      if (actionInFlight === ticket) actionInFlight = null
    }
  }

  async function runPreview(
    rawSelection: AgentContextSelection,
    baseForSelection?: AgentContextSelection,
  ): Promise<void> {
    const selection = normalizeAgentContextSelection(rawSelection)
    if (selection.selection) {
      if (baseForSelection) selectionPreviewBase = stripReadingSelection(baseForSelection)
    } else {
      selectionPreviewBase = null
    }
    previewAbort?.abort()
    const controller = new AbortController()
    previewAbort = controller
    const ticket = ++previewTicket
    /** 这次预览是否还能写回快照：换了选择/解绑了线程之后，它讲的是上一份事实。 */
    const stale = (): boolean => controller.signal.aborted || ticket !== previewTicket
    const hasSelection = Boolean(
      selection.goalId ||
        (selection.documentId && selection.learningUnitId) ||
        selection.studyThreadId ||
        selection.selection ||
        selection.scope === 'global',
    )
    if (!hasSelection) {
      patch({
        context: { selection, preview: null, loading: false, error: null, stale: false },
      })
      return
    }
    patch({
      context: {
        ...state.context,
        selection,
        preview: null,
        loading: true,
        error: null,
        stale: false,
      },
    })
    // The identifiers are remembered across a refresh; the preview is re-derived
    // on recover, so the text a user confirms is always the current text.
    remember(selection)
    try {
      const preview = await getLearningContext(
        {
          goalId: selection.goalId,
          documentId: selection.documentId,
          learningUnitId: selection.learningUnitId,
          ...(selection.studyThreadId ? { studyThreadId: selection.studyThreadId } : {}),
          ...(selection.scope === 'global' ? { scope: selection.scope } : {}),
          ...(selection.selection ? { selection: selection.selection } : {}),
          ...selection.submissionRef,
        },
        controller.signal,
      )
      if (stale()) return
      if (!preview || typeof preview !== 'object' || !preview.stamp) {
        if (selection.scope === 'global') {
          // 全局事实是始终可用的背景资料：预览读不到时不伪造内容，也不挡发送；
          // 后端会在发送时解析同一份有界投影。
          patch({ context: { selection, preview: null, loading: false, error: null, stale: false } })
          return
        }
        throw new Error('读取学习上下文失败：响应格式不正确。')
      }
      const ref = selection.submissionRef
      const resolved = preview.thread?.referencedSubmission
      if (ref && (
        resolved?.observationId !== ref.submissionObservationId ||
        resolved.artifactId !== ref.submissionArtifactId ||
        !preview.stamp.submissionFingerprint
      )) {
        throw new Error('未能确认引用的作答，请重新选择或移除引用后发送。')
      }
      patch({
        context: { selection, preview, loading: false, error: null, stale: false },
      })
    } catch (reason) {
      if (isCancellation(reason) || stale()) return
      patch({
        context: {
          selection,
          preview: null,
          loading: false,
          error: describeRunError(reason),
          stale: false,
        },
      })
    } finally {
      if (previewAbort === controller) previewAbort = null
    }
  }

  function contextPayload(): Record<string, unknown> | undefined {
    const { selection, preview } = state.context
    const selectionConfirmed = Boolean(
      selection.selection &&
        selectionPreviewMatches(preview?.selection, selection.selection),
    )
    if (selection.scope === 'global') {
      const payload: Record<string, unknown> = { scope: 'global' }
      for (const [key, value] of Object.entries(preview?.stamp ?? {})) {
        if (key.startsWith('selection') || value === null || value === undefined) continue
        payload[key] = value
      }
      return payload
    }
    if (!preview) return undefined
    const payload: Record<string, unknown> = { ...selection.submissionRef }
    if (selection.goalId) payload.goalId = selection.goalId
    if (selection.documentId && selection.learningUnitId) {
      payload.documentId = selection.documentId
      payload.learningUnitId = selection.learningUnitId
    }
    if (selection.studyThreadId) payload.studyThreadId = selection.studyThreadId
    if (selection.selection && selectionConfirmed) {
      const picked = selection.selection
      payload.selection = {
        documentId: picked.documentId,
        learningUnitId: picked.learningUnitId,
        contentRevisionId: picked.contentRevisionId,
        blockId: picked.blockId,
        charStart: picked.charStart,
        charEnd: picked.charEnd,
        quote: picked.quote,
      }
    }
    for (const [key, value] of Object.entries(preview.stamp ?? {})) {
      if (key.startsWith('selection') && !selectionConfirmed) continue
      if (value !== null && value !== undefined) payload[key] = value
    }
    if (selection.studyThreadId) {
      payload.centralWorkbench = centralWorkbenchForThread(selection.studyThreadId)
    }
    return payload
  }

  async function sendRun(
    text: string,
    selectionSettle?: {
      selection: ReadingSelectionRequest
      base: AgentContextSelection
    },
    options?: { omitContext?: boolean },
  ): Promise<boolean> {
    const input = text.trim()
    // 运行中不创建第二条 run：按钮已禁用，这里再挡一次程序化提交。
    // 例外只有一条：用户已经点过“停止”（`cancelRequested`）→ 输入立刻可用，不等取消
    // 请求的响应；服务端真的还忙着的话，它自己会用 409 CONVERSATION_BUSY 告诉用户。
    if (!input || state.sending || runBlocksSending(state.run)) return false

    const ticket = generation
    const originThread = draftScope()
    let controller: AbortController | null = null
    /** 用户已经看见的那份上下文是否还在（钩子可能把选择/预览换掉）。 */
    function contextBlocked(): boolean {
      if (options?.omitContext) return false
      const { selection, preview } = state.context
      if (state.context.stale) return true
      const wantsContext = Boolean(
        selection.goalId ||
          (selection.documentId && selection.learningUnitId) ||
          selection.studyThreadId ||
          selection.selection,
      )
      return wantsContext && !preview
    }

    // 先占位，再等钩子：钩子要做一次异步的草稿落盘 + 上下文重读，那段时间里
    // `sending` 仍是 false 的话，第二次点击就能走进同一条发送路径（D-32）。
    patch({ sending: true, error: null, activeReviewBasis: null })
    let confirmedSelection: AgentContextSelection = state.context.selection

    try {
      if (beforeSendHook && !options?.omitContext) {
        await beforeSendHook()
        // 钩子期间面板被关/换了作用域：这一次不算数（不创建 run）。
        if (ticket !== generation || originThread !== draftScope()) return false
        // 钩子本身又把上下文改坏了（如落盘失败后预览失效）：不拿用户没看过的内容发。
        if (contextBlocked()) return false
      } else if (contextBlocked()) {
        return false
      }

      confirmedSelection = state.context.selection
      const context = options?.omitContext ? undefined : contextPayload()
      const next = new AbortController()
      controller = next
      inFlight = next

      const run = await createRun(
        {
          input,
          teachingMode: state.teachingMode,
          ...(state.conversationId ? { conversationId: state.conversationId } : {}),
          ...(context ? { context } : {}),
        },
        next.signal,
      )
      // 面板已关闭（或整仓重置）：结果一律丢弃，不创建 tracker（W-1）。
      if (ticket !== generation) return false
      patch({ conversationId: run.conversationId, blockedRunId: null })
      const ownsSettleSelection =
        !options?.omitContext &&
        selectionSettle !== undefined &&
        sameReadingSelection(state.context.selection.selection, selectionSettle.selection)
      if (
        !options?.omitContext &&
        !ownsSettleSelection &&
        (state.context.selection.submissionRef || state.context.selection.selection)
      ) {
        void runPreview({
          ...stripReadingSelection(state.context.selection),
          submissionRef: undefined,
        })
      }
      // 第一条 run 建出对话后，这次会话的即时选择才落到「这个对话」名下：
      // 在这之前没有可归属的作用域，写盘只会变成一个全局默认值。
      persistTeachingMode()
      remember()
      await adoptRun(run.runId, run, ticket)
      // The user message is durable on the server; refresh so the transcript
      // shows it without a local echo that could drift from the stored rows.
      await refreshTranscript()
      if (
        !options?.omitContext &&
        selectionSettle &&
        sameReadingSelection(
          state.context.selection.selection,
          selectionSettle.selection,
        )
      ) {
        await runPreview({
          ...stripReadingSelection(selectionSettle.base),
          submissionRef: undefined,
        })
      }
      return true
    } catch (reason) {
      if (ticket !== generation) return false
      // 关闭面板引起的中止不是用户可见的错误。
      if (isCancellation(reason)) return false
      if (reason instanceof AgentApiError && reason.code === 'CONVERSATION_BUSY') {
        patch({
          blockedRunId: reason.runId,
          error: describeRunError(reason),
        })
        await refreshTranscript()
        return false
      }
      if (reason instanceof AgentApiError && reason.code === 'STALE_CONTEXT') {
        // An old refusal belongs to what was sent, not to a context the user
        // switched to while the request was in flight.
        if (!sameContextSelection(state.context.selection, confirmedSelection)) {
          return false
        }
        patch({
          context: { ...state.context, stale: true, error: describeRunError(reason) },
        })
        // Re-resolve so the panel shows the *new* text the user must confirm.
        await runPreview(state.context.selection)
        if (
          ticket === generation &&
          sameContextSelection(state.context.selection, confirmedSelection)
        ) {
          patch({ context: { ...state.context, stale: true } })
        }
        return false
      }
      patch({ error: describeRunError(reason) })
      return false
    } finally {
      if (controller !== null && inFlight === controller) inFlight = null
      if (ticket === generation) patch({ sending: false })
    }
  }

  return {
    getSnapshot() {
      return state
    },

    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },

    getDraft,

    setDraft(text) {
      if (text) drafts.set(draftScope(), text)
      else drafts.delete(draftScope())
      notifyDraft()
    },

    subscribeDraft(listener) {
      draftListeners.add(listener)
      return () => {
        draftListeners.delete(listener)
      }
    },

    setTeachingMode(mode) {
      // 值没变也要 emit：订阅方是「订阅 → setState 镜像」，若上一次写入落在它的
      // render 与订阅之间（撕裂），面板会停在旧值；用户再点一次必须能把订阅者
      // 修回当前快照，而不是被同名 early-return 吞掉（表现为按钮点了没反应）。
      patch({ teachingMode: mode })
      // 显式改节奏只覆盖**当前作用域**那一条：不写全局，也不动别的线程/对话。
      modeChosenInScope = true
      persistTeachingMode()
    },

    async send(text) {
      return sendRun(text)
    },

    async startCoachReview(input) {
      if (state.sending || runActive()) {
        return {
          ok: false,
          kind: 'busy',
          message: '教练正在处理上一条回复，请等待完成或先停止后再请教练看这次作答。',
          reason: 'conversation_busy',
          blockedRunId: state.run?.runId ?? null,
        }
      }
      const ticket = generation
      if (beforeSendHook) {
        await beforeSendHook()
        if (ticket !== generation) {
          return {
            ok: false,
            kind: 'failed',
            message: '当前学习线程已切换，这次点评已取消。',
            reason: null,
          }
        }
        if (state.sending || runActive()) {
          return {
            ok: false,
            kind: 'busy',
            message: '教练正在处理上一条回复，请等待完成或先停止后再请教练看这次作答。',
            reason: 'conversation_busy',
            blockedRunId: state.run?.runId ?? null,
          }
        }
      }

      const controller = new AbortController()
      inFlight = controller
      patch({ sending: true, error: null })

      try {
        const created = await requestCoachReview(
          {
            ...input,
            context: { centralWorkbench: centralWorkbenchForThread(input.threadId) },
          },
          controller.signal,
        )
        if (ticket !== generation) {
          return {
            ok: false,
            kind: 'failed',
            message: '当前学习线程已切换，这次点评已取消。',
            reason: null,
          }
        }
        patch({
          conversationId: created.conversationId,
          blockedRunId: null,
          activeReviewBasis: created.reviewBasis,
        })
        persistTeachingMode()
        remember()
        await adoptRun(created.runId, null, ticket)
        await refreshTranscript()
        return {
          ok: true,
          runId: created.runId,
          conversationId: created.conversationId,
          reviewBasis: created.reviewBasis,
        }
      } catch (reason) {
        if (ticket !== generation || isCancellation(reason)) {
          return {
            ok: false,
            kind: 'failed',
            message: '点评请求已取消。',
            reason: null,
          }
        }
        if (reason instanceof AgentApiError) {
          if (reason.code === 'CONVERSATION_BUSY') {
            patch({
              blockedRunId: reason.runId,
              error: describeRunError(reason),
            })
            await refreshTranscript()
            return {
              ok: false,
              kind: 'busy',
              message: describeRunError(reason),
              reason: reason.reason,
              blockedRunId: reason.runId,
            }
          }
          if (reason.code === 'MODEL_NOT_CONFIGURED') {
            return {
              ok: false,
              kind: 'model_not_configured',
              message: describeRunError(reason),
              reason: reason.reason,
            }
          }
          if (reason.code === 'REVISION_CONFLICT' && reason.reason === 'thread_revision_stale') {
            return {
              ok: false,
              kind: 'thread_revision_stale',
              message: '学习线程已有新变化，请先刷新当前线程后再请教练看这次作答。',
              reason: reason.reason,
            }
          }
          if (reason.code === 'RESOURCE_NOT_FOUND' && reason.reason === 'submission_not_in_thread') {
            return {
              ok: false,
              kind: 'submission_not_in_thread',
              message: '这次作答不属于当前学习线程，无法在当前线程内请教练点评。',
              reason: reason.reason,
            }
          }
        }
        return {
          ok: false,
          kind: 'failed',
          message: describeRunError(reason),
          reason: reason instanceof AgentApiError ? reason.reason : null,
        }
      } finally {
        if (inFlight === controller) inFlight = null
        if (ticket === generation) patch({ sending: false })
      }
    },

    /**
     * 真正发起「解释这一步」（#390）。
     *
     * 与 `startCoachReview` 同构：忙碌前置 → `sending` → 客户端 → `adoptRun` → `refreshTranscript`。
     * 不需要 `beforeSendHook`：提示词由服务端从这条建议组装，本端没有草稿要同步。
     *
     * 事实边界：回执只说明服务端受理了这次发起；「已发起」只由回读投影里的
     * `explainRunId` 给出，因此这里绝不往消息里写任何本地成功状态。
     */
    async startCoachExplain(threadId, recommendationId) {
      if (state.sending || runActive()) {
        return {
          ok: false,
          kind: 'busy',
          message: '教练正在回复上一条，请等待完成或先停止后再继续这一步解释。',
          reason: 'conversation_busy',
          blockedRunId: state.run?.runId ?? null,
        }
      }

      const ticket = generation
      const controller = new AbortController()
      inFlight = controller
      patch({ sending: true, error: null })

      try {
        const started = await requestCoachExplain(threadId, recommendationId, {
          signal: controller.signal,
          context: { centralWorkbench: centralWorkbenchForThread(threadId) },
        })
        if (ticket !== generation) {
          return {
            ok: false,
            kind: 'failed',
            message: '当前学习线程已切换，这一步解释已取消。',
            reason: null,
          }
        }
        patch({ conversationId: started.conversationId, blockedRunId: null })
        persistTeachingMode()
        remember()
        await adoptRun(started.runId, null, ticket)
        await refreshTranscript()
        return { ok: true, runId: started.runId, conversationId: started.conversationId }
      } catch (reason) {
        if (ticket !== generation || isCancellation(reason)) {
          return {
            ok: false,
            kind: 'failed',
            message: '发起这一步解释已取消。',
            reason: null,
          }
        }
        if (reason instanceof StudyThreadApiError) {
          if (reason.code === 'CONVERSATION_BUSY') {
            const blockedRunId =
              typeof reason.details?.runId === 'string' ? reason.details.runId : null
            const message = '教练正在回复上一条，请等待完成或先停止后再继续这一步解释。'
            patch({ blockedRunId, error: message })
            await refreshTranscript()
            return {
              ok: false,
              kind: 'busy',
              message,
              reason: reason.reason,
              blockedRunId,
            }
          }
          if (reason.code === 'MODEL_NOT_CONFIGURED') {
            return {
              ok: false,
              kind: 'model_not_configured',
              message:
                describeModelNotConfigured(reason.reason)
                ?? '模型尚未配置：服务端没有可用的运行时、模型路由或凭证。',
              reason: reason.reason,
            }
          }
          if (reason.code === 'RESOURCE_NOT_FOUND' && reason.reason === 'recommendation_not_found') {
            return {
              ok: false,
              kind: 'recommendation_not_found',
              message: '找不到这条建议，请刷新当前线程后再试。',
              reason: reason.reason,
            }
          }
          if (reason.code === 'REVISION_CONFLICT' && reason.reason === 'recommendation_not_accepted') {
            return {
              ok: false,
              kind: 'recommendation_not_accepted',
              message: '这条建议还没有被采纳，先采纳它再发起这一步解释。',
              reason: reason.reason,
            }
          }
          if (reason.code === 'REVISION_CONFLICT' && reason.reason === 'recommendation_not_explain') {
            return {
              ok: false,
              kind: 'recommendation_not_explain',
              message: '这条建议不是「解释这一步」，无法发起解释。',
              reason: reason.reason,
            }
          }
        }
        return {
          ok: false,
          kind: 'failed',
          message:
            reason instanceof Error && reason.message
              ? reason.message
              : '发起这一步解释失败，请稍后重试。',
          reason: reason instanceof StudyThreadApiError ? reason.reason : null,
        }
      } finally {
        if (inFlight === controller) inFlight = null
        if (ticket === generation) patch({ sending: false })
      }
    },

    updateRecommendationStatus(recommendationId, status) {
      let changed = false
      const nextMessages = state.messages.map((message) => {
        if (!message.recommendations?.length) return message
        let messageChanged = false
        const nextRecommendations = message.recommendations.map((rec) => {
          if (rec.recommendationId !== recommendationId || rec.status === status) return rec
          messageChanged = true
          return { ...rec, status }
        })
        if (!messageChanged) return message
        changed = true
        return { ...message, recommendations: nextRecommendations }
      })
      if (changed) patch({ messages: nextMessages })
    },

    async refreshTranscript() {
      await refreshTranscript()
    },

    async stop() {
      const current = tracker
      if (!current) return
      // 先停本地轮询，再用 cancel() 显式取消服务端 run：两步都不省略。
      current.stop()
      try {
        await current.cancel()
      } catch (reason) {
        patch({ error: describeRunError(reason) })
      }
      await refreshTranscript()
    },

    async recover() {
      // A live run keeps its tracker and events: nothing to recover.
      if (state.run) return
      // 恢复是异步的：换对话/切线程之后，它的写回属于上一个作用域。
      const ticket = generation
      if (!state.conversationId) {
        const remembered = readSessionMemory()
        if (remembered.selection.studyThreadId) {
          // A thread-bound selection must never be restored as Today's global
          // context. Its server rows stay intact for an explicit return to that
          // thread; the panel starts unbound instead of resurrecting the old one.
          writeSessionMemory({
            conversationId: null,
            runId: null,
            selection: EMPTY_CONTEXT_SELECTION,
          })
        }
      }
      if (state.conversationId) {
        // Reopened after the panel was closed (or a remount): the server may have
        // finished the run meanwhile. The transcript is the authoritative answer,
        // so refetch it instead of leaving the panel with neither run nor reply.
        await refreshTranscript()
        if (ticket !== generation) return
        // If the remembered run is still active (a hung runtime keeps it active),
        // adopt it so the user's "stop" is reachable instead of a silent dead end.
        const remembered = readSessionMemory()
        if (remembered.runId && state.run === null) {
          try {
            const run = await getRun(remembered.runId)
            if (ticket !== generation) return
            if (state.conversationId !== remembered.conversationId) return
            if (run.conversationId !== remembered.conversationId) {
              // Local session memory is not a fact source: a run that belongs to
              // another conversation must never be tracked (or stopped) here.
              forgetRun(remembered.conversationId, remembered.selection)
              return
            }
            if (!TERMINAL_RUN_STATES.has(run.state)) {
              await adoptRun(run.runId, run, ticket)
            }
          } catch {
            // The run is gone: the transcript above is the whole truth.
          }
        }
        return
      }
      if (recovery) return recovery
      recovery = (async () => {
        const memory = readSessionMemory()
        if (memory.selection.studyThreadId) return
        if (!memory.conversationId) return
        patch({ restoring: true })
        // Load into locals first: a "new conversation" during the restore must be
        // able to abandon it (the generation guard below), which is only true if
        // nothing is written to the snapshot before that check.
        let loaded: AgentMessage[] | null = null
        let projected: string[] = []
        let gone = false
        let error: string | null = null
        try {
          const [loadedMessages, projectedIds] = await Promise.all([
            readAllMessages(memory.conversationId),
            readConversationArtifactIds(memory.conversationId),
          ])
          loaded = loadedMessages
          projected = projectedIds
        } catch (reason) {
          if (reason instanceof AgentApiError && reason.code === 'RESOURCE_NOT_FOUND') {
            gone = true
          } else {
            error = describeRunError(reason)
          }
        }
        if (ticket !== generation) return
        if (gone) {
          patch({
            restoring: false,
            transcriptError: '这个对话在本地服务里找不到了；可以点“新对话”重新开始。',
          })
          return
        }
        patch({
          conversationId: memory.conversationId,
          messages: loaded ?? [],
          transcriptError: error,
          restoring: false,
          // 恢复的是「这个对话」：节奏读它自己的已存值。只有在用户还没在这个作用域
          // 里显式选过时才能被存储值接管（否则晚到的恢复会把刚点的按钮改回去）。
          teachingMode: modeChosenInScope
            ? state.teachingMode
            : resolveTeachingMode({ conversationId: memory.conversationId }),
          // 只从这次 conversation 自己的消息/run 事件恢复卡片；旧消息没有 refs 也不报错。
          // `projected` 来自 GET /conversations/:id/artifacts，覆盖旧库与更早历史。
          artifactIds: mergeArtifactIds(
            state.artifactIds,
            mergeArtifactIds(extractArtifactIdsFromMessages(loaded ?? []), projected),
          ),
        })
        // The user's goal/material selection is restored as identifiers and
        // previewed again (never replayed from a stored stamp), so a changed or
        // deleted selection surfaces as a visible preview error instead of a
        // silent "no material" turn.
        if (
          memory.selection.goalId ||
          memory.selection.learningUnitId ||
          memory.selection.studyThreadId ||
          memory.selection.scope === 'global'
        ) {
          await runPreview(memory.selection)
          if (ticket !== generation) return
        }
        if (!memory.runId || error) return
        try {
          const run = await getRun(memory.runId)
          if (ticket !== generation) return
          if (state.conversationId !== memory.conversationId) return
          if (run.conversationId !== memory.conversationId) {
            // The remembered run belongs to another conversation: drop the id and
            // keep the refetched transcript as the only truth.
            forgetRun(memory.conversationId, memory.selection)
            return
          }
          await adoptRun(run.runId, run, ticket)
          // A terminal run has nothing to poll: show its real state (including an
          // interrupted one from a backend restart) and the transcript that
          // belongs to it.
          if (TERMINAL_RUN_STATES.has(run.state)) await refreshTranscript()
        } catch (reason) {
          // 晚到的失败属于上一个作用域：不得把 run/error 写进新对话。
          if (ticket !== generation) return
          // The remembered run is gone: say so instead of pretending it finished.
          if (reason instanceof AgentApiError && reason.code === 'RESOURCE_NOT_FOUND') {
            patch({ run: null })
            remember()
            return
          }
          patch({ error: describeRunError(reason) })
        }
      })()
      try {
        await recovery
      } finally {
        recovery = null
      }
    },

    newConversation() {
      generation += 1
      inFlight?.abort()
      inFlight = null
      stopTracker()
      previewAbort?.abort()
      previewAbort = null
      previewTicket += 1
      const keptSelection = stripReadingSelection(state.context.selection)
      const droppedSelectionPreview = Boolean(
        state.context.selection.selection || state.context.preview?.selection,
      )
      patch({
        ...emptySnapshot(state.preferCoachFollowUp),
        // 「新对话」：只有用户这次显式选过才把实时选择带过去。从存储读来的上一个
        // 对话的偏好属于那个对话，新对话回到产品默认，等用户在这里选。
        teachingMode: modeChosenInScope ? state.teachingMode : DEFAULT_TEACHING_MODE,
        context: {
          ...state.context,
          selection: keptSelection,
          ...(droppedSelectionPreview
            ? { preview: null, loading: false, error: null }
            : {}),
          stale: false,
        },
      })
      if (keptSelection.submissionRef || droppedSelectionPreview) {
        void runPreview({ ...keptSelection, submissionRef: undefined })
      }
      // 新对话是新的作用域：上一个对话里「已显式选过」的记账不跟过来。
      modeChosenInScope = false
      // 动作与响应事实属于上一个 run/对话。
      actionOutcomes.clear()
      actionInFlight = null
      writeSessionMemory({ conversationId: null, runId: null, selection: state.context.selection })
    },

    clearThreadConversation() {
      const { conversationId, context, messages, restoring, sending, note, blockedRunId } = state
      if (!context.selection.studyThreadId || !conversationId || restoring || sending || runActive() || note?.save.status === 'saving' || blockedRunId) return
      const lastMessage = messages.at(-1)
      if (lastMessage) clearedThreadMessages.set(conversationId, lastMessage.seq)
      discard()
      patch({ messages: [], note: null })
      remember()
    },

    setPreferCoachFollowUp(enabled) {
      try {
        globalThis.localStorage?.setItem(COACH_FOLLOW_UP_KEY, String(enabled))
      } catch {
        // Keep the current session usable when storage is unavailable.
      }
      patch({ preferCoachFollowUp: enabled })
    },

    async quoteSubmission({ threadId, ...submissionRef }) {
      if (state.sending || state.context.selection.studyThreadId !== threadId) return
      await runPreview({ ...state.context.selection, submissionRef })
    },

    async removeSubmissionRef() {
      if (state.sending || !state.context.selection.submissionRef) return
      await runPreview({ ...state.context.selection, submissionRef: undefined })
    },

    async setContext(selection) {
      await runPreview(stripReadingSelection(selection))
    },

    invalidateSelectionPreview(expected) {
      const ownsSelection = Boolean(state.context.selection.selection)
      const ownsPreview = Boolean(state.context.preview?.selection)
      if (!ownsSelection && !ownsPreview) return
      if (
        expected &&
        !sameReadingSelection(state.context.selection.selection, expected) &&
        !selectionPreviewMatches(state.context.preview?.selection, expected)
      ) {
        return
      }
      previewTicket += 1
      previewAbort?.abort()
      previewAbort = null
      const base = stripReadingSelection(
        selectionPreviewBase ?? state.context.selection,
      )
      if (hasPersistentContext(base)) {
        void runPreview(base)
        return
      }
      selectionPreviewBase = null
      patch({
        context: {
          selection: base,
          preview: null,
          loading: false,
          error: null,
          stale: false,
        },
      })
    },

    async askSelection(selection, input) {
      if (state.sending || runBlocksSending(state.run)) {
        return {
          ok: false,
          message: '教练还在回复上一条：等它完成，或先点“停止”再发送。',
        }
      }
      const trimmed = input.trim()
      if (!trimmed) return { ok: false, message: '请输入要问教练的话。' }
      const priorBase = stripReadingSelection(state.context.selection)
      const base = normalizeAgentContextSelection(priorBase)
      const expected = normalizeAgentContextSelection({ ...base, selection })
      const ticket = { generation, scope: selectionScopeKey(expected) }
      await runPreview(expected, priorBase)
      const sameBase =
        generation === ticket.generation &&
        selectionScopeKey(
          normalizeAgentContextSelection(stripReadingSelection(state.context.selection)),
        ) === ticket.scope
      if (
        !sameBase ||
        !sameReadingSelection(state.context.selection.selection, selection)
      ) {
        await releaseAttemptedSelection(selection, priorBase)
        return {
          ok: false,
          message: '学习上下文或资料已经切换，这段选段没有发送；请重新选择后再确认。',
        }
      }
      if (state.context.error) {
        const message = state.context.error
        await releaseAttemptedSelection(selection, priorBase)
        return { ok: false, message }
      }
      if (!selectionPreviewMatches(state.context.preview?.selection, selection)) {
        await releaseAttemptedSelection(selection, priorBase)
        return { ok: false, message: '未能确认这段选段，请重新选择后再试。' }
      }
      const accepted = await sendRun(trimmed, { selection, base: priorBase })
      if (!accepted) {
        const message =
          state.error ?? state.context.error ?? '这次提问没有发送，请稍后再试。'
        await releaseAttemptedSelection(selection, priorBase)
        return { ok: false, message }
      }
      return { ok: true }
    },

    async askDraftStep({
      noteId,
      noteRevision,
      stepText,
      question,
      expectedResult,
      actualResult,
    }) {
      if (state.sending || runBlocksSending(state.run)) {
        return {
          ok: false,
          message: '教练还在回复上一条：等它完成，或先点“停止”再发送。',
        }
      }
      if (hintBlocksNext()) {
        return {
          ok: false,
          message: '上一条提示还在生成：等它完成，或先点“停止”再发送。',
        }
      }
      const scopeId = noteId.trim()
      const step = stepText.trim()
      if (!scopeId) return { ok: false, message: '这篇笔记还没有可用的标识，没有发送求助。' }
      if (!step) return { ok: false, message: '先选中草稿里的一步。' }
      const revision =
        typeof noteRevision === 'number' &&
        Number.isInteger(noteRevision) &&
        noteRevision >= 1
          ? noteRevision
          : undefined
      const revisionField = hintRevision(revision)
      const expected = expectedResult?.trim() ?? ''
      const actual = actualResult?.trim() ?? ''
      const lead =
        question.trim() ||
        '只针对我选中的这一步，给我一个下一步思路提示，不要直接给出完整推导。'
      let messageInput = `${lead}\n\n【选中的一步】\n${step}`
      if (revision !== undefined) messageInput += `\n\n【版本】\n${revision}`
      if (expected) messageInput += `\n\n【预期结果】\n${expected}`
      if (actual) messageInput += `\n\n【实际结果】\n${actual}`
      const epoch = ++hintEpoch
      stopHintTracker()
      const controller = new AbortController()
      hintAbort = controller
      patchHint({ status: 'sending', noteId: scopeId, ...revisionField })
      let run: RunView
      try {
        // 隔离的提示请求：不传既有 `conversationId`（服务端新建干净对话，历史为空），
        // 不传任何学习上下文/线程；也不把这次 run 接管成面板当前对话——
        // 否则既有对话/线程历史会进提示，而提示会写进被绑定的线程并撞掉用户的对话状态。
        run = await createRun(
          { input: messageInput, teachingMode: state.teachingMode },
          controller.signal,
        )
      } catch (reason) {
        if (hintAbort === controller) hintAbort = null
        if (epoch !== hintEpoch) {
          return { ok: false, message: '这次求助已停止，没有发送。' }
        }
        const message = isCancellation(reason)
          ? '这次求助已停止，没有发送。'
          : reason instanceof Error && reason.message.startsWith('请求超时')
            ? '发送超时：已中止这次请求；服务端可能已经启动了这次提示，但本界面没有拿到运行标识，不会自动重试。'
            : describeRunError(reason)
        patchHint({ status: 'failed', noteId: scopeId, ...revisionField, runId: null, message })
        return { ok: false, message }
      }
      if (hintAbort === controller) hintAbort = null
      // 已经被停止或 `reset()` 取消：拿到 runId 也不能把一个没有界面入口的运行
      // 默默留在服务端，立即按用户取消收尾。
      if (epoch !== hintEpoch) {
        void cancelRun(run.runId, 'user').catch(() => {
          // 取消失败只能留给服务端超时/停止语义；客户端已不再跟踪这条提示。
        })
        return { ok: false, message: '这次求助已停止，没有发送。' }
      }
      adoptHintRun(run, scopeId, epoch, revision)
      return { ok: true }
    },

    subscribeDraftHint(listener) {
      hintListeners.add(listener)
      return () => {
        hintListeners.delete(listener)
      }
    },

    getDraftHint() {
      return hintState
    },

    async stopDraftHint() {
      // 发送期：中止在途的 createRun 并记下停止意图（hintEpoch +1），迟到的
      // 运行即使建出来也会立刻取消，不会留下没有停止入口的孤儿。
      if (hintState.status === 'sending') {
        const noteId = hintState.noteId
        const revisionField = hintRevision(hintState.noteRevision)
        hintEpoch += 1
        const controller = hintAbort
        hintAbort = null
        controller?.abort()
        patchHint({
          status: 'stopped',
          noteId,
          ...revisionField,
          runId: null,
          conversationId: null,
          runState: null,
        })
        return { ok: true }
      }
      if (hintState.status === 'reading') {
        // 运行已到终态、还在取回助手回复：用户点停止同样作废这一次取回，
        // 迟到的回复不得写回，立刻允许带着草稿重试。
        const noteId = hintState.noteId
        const revisionField = hintRevision(hintState.noteRevision)
        const runId = hintState.runId
        const conversationId = hintState.conversationId
        hintEpoch += 1
        stopHintTracker()
        patchHint({
          status: 'stopped',
          noteId,
          ...revisionField,
          runId,
          conversationId,
          runState: 'completed',
        })
        return { ok: true }
      }
      const current = hintTracker
      if (!current || hintState.status !== 'running') return { ok: true }
      try {
        await current.cancel('user')
        return { ok: true }
      } catch (reason) {
        return {
          ok: false,
          message: `停止请求没有送达：${describeRunError(reason)}。提示可能还在生成，可以再点一次停止。`,
        }
      }
    },

    async enterGlobalScope() {
      const { selection, preview, loading, error } = state.context
      if (selection.studyThreadId) return
      if (selection.goalId || selection.documentId || selection.learningUnitId) return
      if (selection.scope === 'global') {
        if (!preview && !loading && !error) await runPreview(selection)
        return
      }
      await runPreview({
        goalId: null,
        documentId: null,
        learningUnitId: null,
        scope: 'global',
      })
    },

    releaseStudyThread(keepStudyThreadId) {
      const bound = state.context.selection.studyThreadId ?? null
      if (bound !== null && bound !== keepStudyThreadId) {
        unbindStudyThread()
        return
      }
      if (keepStudyThreadId === null) {
        // 路由已不在任何线程上：记住的旧线程选择也不能在恢复时复活。
        const remembered = readSessionMemory()
        if (remembered.selection.studyThreadId) {
          writeSessionMemory({
            conversationId: null,
            runId: null,
            selection: EMPTY_CONTEXT_SELECTION,
          })
        }
      }
    },

    releaseStudyThreadBinding(studyThreadId) {
      const bound = state.context.selection.studyThreadId ?? null
      // 只解绑自己那一条：已经换成别的线程时，本实例的清理无权动它。
      if (bound === null || bound !== studyThreadId) return
      // 这条线程的 run 还在跑：绑定是它被重新挂回去时的身份，撤掉会丢掉跟踪。
      if (state.sending || runActive()) return
      unbindStudyThread()
    },

    async bindStudyThread({ studyThreadId, conversationId, forceRefresh = false }) {
      const sameThread = state.context.selection.studyThreadId === studyThreadId
      const sameConversation = (state.conversationId ?? null) === (conversationId ?? null)
      if (sameThread && sameConversation && !forceRefresh && state.context.preview) {
        return
      }
      if (
        sameThread &&
        (state.sending || runActive()) &&
        (sameConversation || conversationId === null || state.conversationId !== null)
      ) {
        if (state.conversationId) {
          await refreshTranscript()
        }
        if (!state.context.preview) {
          await runPreview(state.context.selection)
        }
        return
      }
      if (!state.context.selection.studyThreadId) {
        // 这是进入线程:留下非线程工作台现场的副本，离开线程时回到它而不是
        // 把线程的对话/工件带到今天，也不清掉进入线程前的全球对话。
        workingScope = {
          conversationId: state.conversationId,
          messages: state.messages,
          transcriptError: state.transcriptError,
          artifactIds: [...state.artifactIds],
          teachingMode: state.teachingMode,
          memory: readSessionMemory(),
        }
      }
      generation += 1
      const ticket = generation
      inFlight?.abort()
      inFlight = null
      stopTracker()
      previewAbort?.abort()
      previewAbort = null

      const nextSelection: AgentContextSelection = {
        goalId: null,
        documentId: null,
        learningUnitId: null,
        studyThreadId,
        ...(sameThread && sameConversation ? { submissionRef: state.context.selection.submissionRef } : {}),
      }
      patch({
        ...emptySnapshot(state.preferCoachFollowUp),
        // 切线程 = 换上下文：读**这个线程**自己的节奏（没有就回到产品默认），
        // 不把上一个线程的选择带过来。
        teachingMode: resolveTeachingMode({ studyThreadId, conversationId }),
        conversationId,
        restoring: Boolean(conversationId),
        context: { ...EMPTY_CONTEXT, selection: nextSelection },
      })
      modeChosenInScope = false
      actionOutcomes.clear()
      actionInFlight = null
      writeSessionMemory({
        conversationId,
        runId: null,
        selection: nextSelection,
      })

      if (conversationId) {
        try {
          // 消息与卡片窄投影并行读：旧库的 assistant 消息没有 refs，卡片仍要能恢复。
          const [messages, projected] = await Promise.all([
            readAllMessages(conversationId),
            readConversationArtifactIds(conversationId),
          ])
          if (ticket !== generation) return
          if (state.conversationId !== conversationId) return
          patch({
            messages,
            transcriptError: null,
            restoring: false,
            artifactIds: mergeArtifactIds(
              state.artifactIds,
              mergeArtifactIds(extractArtifactIdsFromMessages(messages), projected),
            ),
          })
        } catch (reason) {
          if (ticket !== generation) return
          patch({
            restoring: false,
            transcriptError:
              reason instanceof AgentApiError && reason.code === 'RESOURCE_NOT_FOUND'
                ? '这个线程绑定的对话记录在本地服务里不存在，请重新创建或刷新线程。'
                : describeRunError(reason),
          })
        }
      }

      if (ticket !== generation) return
      await runPreview(state.context.selection)
    },

    setBeforeSendHook(hook) {
      beforeSendHook = hook
      return () => {
        if (beforeSendHook === hook) beforeSendHook = null
      }
    },

    markArtifactsViewed() {
      if (state.pendingArtifactIds.length === 0) return
      patch({ pendingArtifactIds: [] })
    },

    async confirmContext() {
      await runPreview(state.context.selection)
    },

    async stopBlockedRun() {
      const runId = state.blockedRunId
      if (!runId) return false
      // 代次 + 同名双重守卫：取消的响应属于发出它的那个作用域。旧会话（或已换了
      // 阻塞对象）返回得晚，不得把**新**会话的阻塞状态清掉（D-32）。
      const ticket = generation
      const stillMine = (): boolean => ticket === generation && state.blockedRunId === runId
      try {
        await cancelRun(runId, 'user')
      } catch (reason) {
        if (!stillMine()) return false
        patch({ error: describeRunError(reason) })
        return false
      }
      if (!stillMine()) return false
      patch({ blockedRunId: null, error: null })
      await refreshTranscript()
      return true
    },

    async confirmToolAction(actionId) {
      return handleToolAction(actionId, 'confirm')
    },

    async rejectToolAction(actionId) {
      return handleToolAction(actionId, 'reject')
    },

    openNoteDraft(message) {
      const { body, goalId } = defaultNoteBody(message)
      const ref = message.refs.find((item) => item?.kind === 'agent_run') ?? {}
      const goalName = typeof ref.goalName === 'string' ? ref.goalName : null
      const unitTitle = typeof ref.unitTitle === 'string' ? ref.unitTitle : null
      const runId = typeof ref.runId === 'string' ? ref.runId : message.id
      patch({
        note: {
          runId,
          noteId: noteIdForRun(runId),
          title: defaultNoteTitle(message, goalName, unitTitle),
          body,
          goalId,
          save: NOTE_SAVE_EDITING,
        },
      })
    },

    updateNoteDraft(patchValue) {
      if (!state.note) return
      patch({
        note: {
          ...state.note,
          ...(patchValue.title !== undefined ? { title: patchValue.title } : {}),
          ...(patchValue.body !== undefined ? { body: patchValue.body } : {}),
        },
      })
    },

    async saveNote() {
      const note = state.note
      if (!note || note.save.status === 'saving') return
      const ticket = generation
      const draftRunId = note.runId
      /**
       * 写回前的代次守卫（D-32）：保存跨越两次网络往返，期间可能换对话、换线程、
       * 关掉草稿。迟到的结果属于上一个作用域，写回去会把已关掉的编辑器重新塞回快照。
       */
      const stillCurrent = (): boolean =>
        generation === ticket && state.note?.runId === draftRunId

      function finish(save: AgentNoteSaveState): void {
        const current = state.note
        if (!current || !stillCurrent()) return
        // 合并进**当前**草稿（用户在保存期间打的字不能被这次写回改回去）。
        patch({ note: { ...current, save } })
      }

      /** 先把「这次要写什么」定下来：之后用户再改也不影响这一次保存。 */
      const draftNote = note
      patch({ note: { ...draftNote, save: { status: 'saving' } } })

      type PreparedNote = {
        noteId: string
        revision: number | null
        existingGoals: string[]
        /** 非空 = 服务端已有同 id 但内容不同的笔记，这次修改没有落盘。 */
        conflict: string | null
      }

      async function prepareNote(previous: AgentNoteSaveState): Promise<PreparedNote> {
        if (previous.status === 'link_pending') {
          // 笔记已经写进去了，只差关联：读它现在的目标集合，不重复创建。
          try {
            const stored = await getNote(previous.noteId)
            return {
              noteId: stored.id,
              revision: stored.revision,
              existingGoals: stored.goalIds ?? [],
              conflict: null,
            }
          } catch {
            return {
              noteId: previous.noteId,
              revision: previous.revision,
              existingGoals: [],
              conflict: null,
            }
          }
        }
        try {
          const created = await createNote({
            title: draftNote.title.trim() || '学习笔记',
            bodyMarkdown: draftNote.body,
            noteId: draftNote.noteId,
            idempotencyKey: draftNote.noteId,
          })
          if (created.status === 'already_applied') {
            // A replay of an earlier save whose response was lost: the note and
            // its goals already exist. Read them so linking cannot drop others.
            try {
              const stored = await getNote(created.note.id)
              return {
                noteId: stored.id,
                revision: stored.revision,
                existingGoals: stored.goalIds ?? [],
                conflict: null,
              }
            } catch {
              // Unreadable now: keep going with what create returned.
            }
          }
          return {
            noteId: created.note.id,
            revision: created.note.revision,
            existingGoals: [],
            conflict: null,
          }
        } catch (reason) {
          if (!isNotesCode(reason, 'IDEMPOTENCY_CONFLICT')) throw reason
          // The id is taken (an earlier save whose response was lost, or the
          // body was edited after a successful save). Verify what is actually
          // stored instead of assuming; never overwrite the existing note.
          let existing
          try {
            existing = await getNote(draftNote.noteId)
          } catch {
            throw reason
          }
          return {
            noteId: existing.id,
            revision: existing.revision,
            existingGoals: existing.goalIds ?? [],
            conflict:
              '这次修改没有保存：这篇笔记已经存在且内容不同。已保存的版本可以打开；'
              + '如果想保留当前修改，请改回原标题/正文后重试，或复制内容到一篇新笔记。',
          }
        }
      }

      try {
        const prepared = await prepareNote(draftNote.save)
        if (!stillCurrent()) return
        if (draftNote.goalId && !prepared.existingGoals.includes(draftNote.goalId)) {
          // A set operation over the goals that are already linked: adding the
          // one goal this save confirmed must not drop the note's other goals.
          try {
            await setNoteGoals(prepared.noteId, [...prepared.existingGoals, draftNote.goalId])
          } catch (reason) {
            finish({
              status: 'link_pending',
              noteId: prepared.noteId,
              revision: prepared.revision,
              message: `笔记已保存，但关联学习目标失败：${
                reason instanceof Error ? reason.message : '请求失败'
              }。可以重试关联，不会重复创建笔记。`,
            })
            return
          }
          if (!stillCurrent()) return
        }
        finish(
          prepared.conflict
            ? {
                status: 'conflict',
                noteId: prepared.noteId,
                revision: prepared.revision,
                message: prepared.conflict,
              }
            : { status: 'saved', noteId: prepared.noteId, revision: prepared.revision },
        )
      } catch (reason) {
        finish({
          status: 'failed',
          message:
            reason instanceof Error && reason.message ? reason.message : '保存笔记失败，请重试',
        })
      }
    },

    closeNoteDraft() {
      patch({ note: null })
    },

    detach(reason) {
      if (reason === 'navigation' || reason === 'crash') {
        // 外层导航或渲染失败都不等于用户关闭；run 与在途 createRun 继续由本 store 跟踪。
        return
      }
      discard()
    },

    reset() {
      discard()
      // 隔离提示也在 reset 时丢掉：不然旧 tracker 会把上一轮测试的回复写回。
      stopHintTracker()
      hintAbort?.abort()
      hintAbort = null
      hintEpoch += 1
      if (hintState.status !== 'idle') patchHint({ status: 'idle' })
      workingScope = null
      drafts.clear()
      notifyDraft()
      recovery = null
      previewAbort?.abort()
      previewAbort = null
      clearedThreadMessages.clear()
      patch({ ...emptySnapshot(), error: null })
      modeChosenInScope = false
      actionOutcomes.clear()
      actionInFlight = null
      writeSessionMemory({ conversationId: null, runId: null, selection: EMPTY_CONTEXT_SELECTION })
    },
  }
}

/** 应用内的唯一实例：挂在模块上，所以跨路由、跨面板卸载都不丢。 */
export const agentSession: AgentSessionStore = createAgentSessionStore()
