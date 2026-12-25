/**
 * OpenUI 视图的 ViewAdapter。
 *
 * 边界：
 * - artifact 由宿主注入的 `resolveArtifact` 提供（W2/W1 接后端；测试用 Fake）。
 *   本模块**不** import `lib/api.ts`，也不发任何请求，所以“打开页面零模型请求”
 *   是结构上的保证，而不是靠约定；
 * - 交互分为本地与提交：本地动作只改 `OpenUIInteractiveState`；只有首次
 *   `submit-answer` 才会调用宿主注入的 `onSubmit`（不直接 fetch，不写库）；
 * - 交互状态按 artifact revision 序列化，随 workspace view state 一起恢复。
 */

import type { ContentRef } from '@/lib/workspace/content-ref'
import type { ViewTarget } from '@/lib/workspace/context-envelope'
import type { ViewAdapter, ViewAdapterInit } from '@/lib/workspace/view-adapter'
import type {
  OpenUIAnswer,
  OpenUIInteraction,
  OpenUISubmission,
} from '@/lib/workspace/openui/actions'
import {
  decodeOpenUIArtifact,
  type OpenUIArtifact,
} from '@/lib/workspace/openui/artifact'
import {
  applyOpenUIInteraction,
  restoreOpenUIState,
  type OpenUIInteractiveState,
} from '@/lib/workspace/openui/state'
import {
  decodeLearningUIContract,
  evaluateContractConditions,
  type LearningUIContract,
  type LearningUIContractFault,
} from '@/lib/workspace/openui/contract'
import {
  decodePracticeFeedback,
  type OpenUIPracticeFeedback,
} from '@/lib/workspace/openui/feedback'
import { decodeArtifactSubmissionHistory, type ArtifactHistorySubmission } from '@/lib/workspace/openui/history'
import type { OpenUIDiagnostic } from '@/lib/workspace/openui/validate'

export type OpenUIHostOptions = {
  /** 取得 artifact 的原始输入（不可信）。宿主负责鉴权与来源。 */
  resolveArtifact: (artifactId: string, revision?: number) => Promise<unknown>
  /** 读取指定修订的正式作答历史（只读回看用）；不传则视图不展示历史。 */
  resolveSubmissions?: (artifactId: string, revision: number) => Promise<unknown>
  /**
   * 读取这份 artifact 的 Learning UI 契约（不可信输入）。
   *
   * 不传则视图完全按老路径渲染；传了而契约不可用时，快照会带一个
   * `contractFault`，视图退回静态内容与文字说明，不猜。
   */
  resolveContract?: (artifactId: string, revision: number) => unknown | Promise<unknown>
  /**
   * 提交回调：由宿主交给领域服务；不在这里写 Attempt。
   *
   * 可以返回本次提交的后端反馈（判定 / 盲区 / 复习跟进），由视图展示；
   * 返回 `void` 仍然是合法实现（例如只写观察、不返回回执）。
   */
  onSubmit?: (
    submission: OpenUISubmission,
  ) => void | OpenUIPracticeFeedback | Promise<void | OpenUIPracticeFeedback>
  now?: () => string
}

/** 一次提交的反馈，连同它属于哪个组件。 */
export type OpenUISubmitFeedback = {
  componentId: string
  feedback: OpenUIPracticeFeedback
}

export type OpenUIHistoryStatus = 'idle' | 'loading' | 'ready' | 'failed'

export type OpenUISnapshot =
  | { status: 'idle' }
  | { status: 'loading' }
  | {
      status: 'ready'
      artifact: OpenUIArtifact
      interactive: OpenUIInteractiveState
      diagnostics: OpenUIDiagnostic[]
      submitError: string | null
      submitFeedback: OpenUISubmitFeedback | null
      readOnly: boolean
      /** 写在快照里的契约；`null` 表示宿主没给或给了但不可用（见 `contractFault`）。 */
      contract: LearningUIContract | null
      contractFault: LearningUIContractFault | null
      historyStatus: OpenUIHistoryStatus
      historySubmissions: ArtifactHistorySubmission[]
      historyError: string | null
      ignoredInteractions: number
      lastIgnoredReason: string | null
    }
  /** 版本不认识：保留原始文本，只读降级。 */
  | { status: 'incompatible'; message: string; raw: string; title: string | null }
  | { status: 'error'; message: string; diagnostics: OpenUIDiagnostic[] }

export type OpenUIRuntime = {
  subscribe(listener: () => void): () => void
  getSnapshot(): OpenUISnapshot
  dispatch(interaction: OpenUIInteraction): void
}

export type OpenUIAdapter = ViewAdapter & { readonly openui: OpenUIRuntime }

export function isOpenUIAdapter(adapter: ViewAdapter | null | undefined): adapter is OpenUIAdapter {
  if (!adapter) return false
  return typeof (adapter as { openui?: unknown }).openui === 'object'
}

export function createOpenUIAdapter(
  init: ViewAdapterInit,
  options: OpenUIHostOptions,
): OpenUIAdapter {
  const listeners = new Set<() => void>()
  const now = options.now ?? (() => new Date().toISOString())

  let snapshot: OpenUISnapshot = { status: 'idle' }
  let loadedRef: ContentRef | null = null
  /** `restoreState` 在 load 之前到达时先存下，等 artifact 就绪再按 revision 判定。 */
  let pendingState: unknown = undefined
  let requestId = 0

  function emit() {
    for (const listener of [...listeners]) listener()
  }

  function recordIgnored(reason: string) {
    if (snapshot.status !== 'ready') return
    snapshot = {
      ...snapshot,
      ignoredInteractions: snapshot.ignoredInteractions + 1,
      lastIgnoredReason: reason,
    }
    emit()
  }

  /**
   * 回滚一次提交失败的本地提交记录。
   *
   * `submissions[componentId]` 是「已提交」的本地锁，回滚它才能让同一组件再发一次请求。
   * 成功后仍保持锁定（`applyOpenUIInteraction` 对已提交组件返回 `ignored`），所以
   * 「重复点击不重复写」与「失败后可重试」是两件事，分别由这里的回滚和那里的锁定保证。
   *
   * 只回滚发起这次提交的那条记录：`recorded` 是当时写进状态的对象引用，重新加载、
   * 恢复快照或在同一组件上的后续提交都会换成另一个引用。
   *
   * 幂等由后端兜底：`submit_artifact_answer` 的 dedupe key 是确定性的
   * `openui:<artifactId>:r<revision>:<componentId>`，同一组件在同一 revision 内重放
   * 只会命中已有的观察记录，不会产生第二条。
   */
  function rollbackSubmission(componentId: string, recorded: OpenUIAnswer, message: string) {
    if (snapshot.status !== 'ready') return
    if (snapshot.interactive.submissions[componentId] !== recorded) return
    const submissions = { ...snapshot.interactive.submissions }
    delete submissions[componentId]
    snapshot = {
      ...snapshot,
      interactive: { ...snapshot.interactive, submissions },
      submitError: message,
    }
    emit()
  }

  function restoreFor(artifact: OpenUIArtifact): {
    interactive: OpenUIInteractiveState
    diagnostics: OpenUIDiagnostic[]
    submitFeedback: OpenUISubmitFeedback | null
  } {
    const restored = restoreOpenUIState(pendingState, artifact)
    const diagnostics: OpenUIDiagnostic[] = []
    if (restored.invalidated && restored.reason === 'revision-mismatch') {
      diagnostics.push({
        level: 'warning',
        code: 'state-invalidated',
        message: '内容已更新，旧的交互状态已失效。',
      })
    }
    const submitFeedback = restored.invalidated
      ? null
      : decodeSavedSubmitFeedback(pendingState, restored.state.submissions)
    return { interactive: restored.state, diagnostics, submitFeedback }
  }

  const openui: OpenUIRuntime = {
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    getSnapshot() {
      return snapshot
    },
    dispatch(interaction) {
      if (snapshot.status !== 'ready') return
      if (snapshot.readOnly) {
        recordIgnored('read-only')
        return
      }
      const blocked = blockedByContract(
        snapshot.contract,
        snapshot.artifact,
        snapshot.interactive,
        interaction.componentId,
      )
      if (blocked) {
        recordIgnored(`contract-${blocked}`)
        return
      }
      const result = applyOpenUIInteraction(snapshot.interactive, interaction, snapshot.artifact, now)
      if (result.ignored && !result.submitted) {
        recordIgnored(result.ignoredReason ?? 'ignored')
        return
      }

      snapshot = { ...snapshot, interactive: result.state }
      emit()

      if (!result.submitted) return
      const submission = result.submitted
      const onSubmit = options.onSubmit
      if (!onSubmit) return

      // 提交进行中：清掉上一次的错误，失败后再回滚。
      // `recorded` 是本次提交在状态里的那条记录，回滚只认它。
      const recorded: OpenUIAnswer | undefined = result.state.submissions[submission.componentId]
      const dispatchRequest = requestId
      snapshot = { ...snapshot, submitError: null }
      emit()

      void Promise.resolve()
        .then(() => onSubmit(submission))
        .then((received) => {
          const feedback = decodePracticeFeedback(received)
          if (!feedback) return
          if (snapshot.status !== 'ready') return
          if (dispatchRequest !== requestId) return
          if (
            snapshot.artifact.artifactId !== submission.artifactId ||
            snapshot.artifact.revision !== submission.revision
          ) {
            return
          }
          snapshot = {
            ...snapshot,
            submitFeedback: { componentId: submission.componentId, feedback },
          }
          emit()
        })
        .catch((reason: unknown) => {
          if (!recorded) return
          if (snapshot.status !== 'ready') return
          if (
            snapshot.artifact.artifactId !== submission.artifactId ||
            snapshot.artifact.revision !== submission.revision
          ) {
            return
          }
          rollbackSubmission(
            submission.componentId,
            recorded,
            reason instanceof Error && reason.message ? reason.message : '提交失败，请稍后重试',
          )
        })
    },
  }

  return {
    rendererKey: 'openui',
    openui,

    async load(ref: ContentRef) {
      loadedRef = ref

      if (ref.kind !== 'openui') {
        snapshot = {
          status: 'error',
          message: '交互视图只接受 openui 引用',
          diagnostics: [],
        }
        emit()
        return
      }

      requestId += 1
      const currentRequest = requestId
      snapshot = { status: 'loading' }
      emit()

      let raw: unknown
      try {
        raw = await options.resolveArtifact(ref.id, ref.revision)
      } catch (reason) {
        if (currentRequest !== requestId) return
        snapshot = {
          status: 'error',
          message:
            reason instanceof Error && reason.message ? reason.message : '读取交互内容失败',
          diagnostics: [],
        }
        emit()
        return
      }

      if (currentRequest !== requestId) return

      const decoded = decodeOpenUIArtifact(raw)

      if (decoded.status === 'incompatible') {
        snapshot = {
          status: 'incompatible',
          message: decoded.message,
          raw: decoded.raw,
          title: decoded.title,
        }
        emit()
        return
      }

      if (decoded.status === 'invalid') {
        snapshot = {
          status: 'error',
          message: decoded.message,
          diagnostics: decoded.diagnostics,
        }
        emit()
        return
      }

      const restored = restoreFor(decoded.artifact)
      const readOnly = typeof ref.revision === 'number'
      const loadHistory = readOnly && Boolean(options.resolveSubmissions)
      const contract = await resolveContractFor(decoded.artifact, options)
      if (currentRequest !== requestId) return
      snapshot = {
        status: 'ready',
        artifact: decoded.artifact,
        interactive: restored.interactive,
        diagnostics: [...decoded.diagnostics, ...restored.diagnostics],
        submitError: null,
        submitFeedback: restored.submitFeedback,
        readOnly,
        contract: contract.contract,
        contractFault: contract.fault,
        historyStatus: loadHistory ? 'loading' : 'idle',
        historySubmissions: [],
        historyError: null,
        ignoredInteractions: 0,
        lastIgnoredReason: null,
      }
      emit()
      if (!loadHistory) return
      void Promise.resolve()
        .then(() => options.resolveSubmissions?.(ref.id, decoded.artifact.revision))
        .then((rawHistory) => {
          if (currentRequest !== requestId) return
          if (snapshot.status !== 'ready') return
          const submissions = decodeArtifactSubmissionHistory(rawHistory)
          snapshot = submissions
            ? { ...snapshot, historyStatus: 'ready', historySubmissions: submissions, historyError: null }
            : {
                ...snapshot,
                historyStatus: 'failed',
                historySubmissions: [],
                historyError: '历史作答格式无法读取。',
              }
          emit()
        })
        .catch((reason: unknown) => {
          if (currentRequest !== requestId) return
          if (snapshot.status !== 'ready') return
          snapshot = {
            ...snapshot,
            historyStatus: 'failed',
            historySubmissions: [],
            historyError:
              reason instanceof Error && reason.message
                ? reason.message
                : '读取历史作答失败。',
          }
          emit()
        })
    },

    readContext(): ViewTarget | null {
      if (snapshot.status !== 'ready') return null
      return {
        paneId: init.paneId,
        tabId: init.tabId,
        resource: snapshot.readOnly
          ? { kind: 'openui', id: snapshot.artifact.artifactId, revision: snapshot.artifact.revision }
          : { kind: 'openui', id: snapshot.artifact.artifactId },
      }
    },

    serializeState() {
      if (snapshot.status !== 'ready') return null
      return {
        artifactRevision: snapshot.artifact.revision,
        interactive: snapshot.interactive,
        ...(snapshot.submitFeedback ? { submitFeedback: snapshot.submitFeedback } : {}),
      }
    },

    restoreState(state: unknown) {
      pendingState = state
      if (snapshot.status !== 'ready' || loadedRef === null) return
      const restored = restoreFor(snapshot.artifact)
      snapshot = {
        ...snapshot,
        interactive: restored.interactive,
        diagnostics: [...snapshot.diagnostics, ...restored.diagnostics],
        submitError: null,
        submitFeedback: restored.submitFeedback,
      }
      emit()
    },

    isDirty() {
      // 交互状态不是领域正文：它随视图状态保存，不构成未保存的笔记/作答。
      return false
    },

    release() {
      requestId += 1
    },
  }
}

/**
 * 契约声明的条件现在是否禁止这个组件。
 *
 * 只做一件事：把本地状态交给 `evaluateContractConditions`（闭集比较 + local
 * state，纯函数）。它不解析模型给的表达式，也不改状态；这里只是拿结果拒绝一次
 * 已经不成立的交互，渲染层另有它自己的禁用展示。
 */
function blockedByContract(
  contract: LearningUIContract | null,
  artifact: OpenUIArtifact,
  state: OpenUIInteractiveState,
  componentId: string,
): 'hidden' | 'disabled' | null {
  if (!contract) return null
  const feedback = evaluateContractConditions(contract, artifact, state)
  if (feedback.hidden.includes(componentId)) return 'hidden'
  if (feedback.disabled.includes(componentId)) return 'disabled'
  return null
}

async function resolveContractFor(
  artifact: OpenUIArtifact,
  options: OpenUIHostOptions,
): Promise<{ contract: LearningUIContract | null; fault: LearningUIContractFault | null }> {
  if (!options.resolveContract) return { contract: null, fault: null }
  let raw: unknown
  try {
    raw = await options.resolveContract(artifact.artifactId, artifact.revision)
  } catch {
    return { contract: null, fault: 'invalid-document' }
  }
  const decoded = decodeLearningUIContract(raw)
  if (decoded.status !== 'ok') {
    return {
      contract: null,
      fault: decoded.issue === 'unsupported-version' ? 'unsupported-version' : 'invalid-document',
    }
  }
  if (
    decoded.contract.revision.artifactId !== artifact.artifactId ||
    decoded.contract.revision.revision !== artifact.revision
  ) {
    return { contract: null, fault: 'contract-revision-mismatch' }
  }
  return { contract: decoded.contract, fault: null }
}

function decodeSavedSubmitFeedback(
  rawState: unknown,
  submissions: OpenUIInteractiveState['submissions'],
): OpenUISubmitFeedback | null {
  if (typeof rawState !== 'object' || rawState === null || Array.isArray(rawState)) {
    return null
  }
  const candidate = (rawState as { submitFeedback?: unknown }).submitFeedback
  if (typeof candidate !== 'object' || candidate === null || Array.isArray(candidate)) {
    return null
  }
  const componentId = (candidate as { componentId?: unknown }).componentId
  if (typeof componentId !== 'string' || !(componentId in submissions)) {
    return null
  }
  const feedback = decodePracticeFeedback((candidate as { feedback?: unknown }).feedback)
  if (!feedback) return null
  return { componentId, feedback }
}
