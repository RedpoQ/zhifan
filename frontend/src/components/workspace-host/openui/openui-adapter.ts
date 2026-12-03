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
import type { OpenUIInteraction, OpenUISubmission } from '@/lib/workspace/openui/actions'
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
  decodePracticeFeedback,
  type OpenUIPracticeFeedback,
} from '@/lib/workspace/openui/feedback'
import type { OpenUIDiagnostic } from '@/lib/workspace/openui/validate'

export type OpenUIHostOptions = {
  /** 取得 artifact 的原始输入（不可信）。宿主负责鉴权与来源。 */
  resolveArtifact: (artifactId: string) => Promise<unknown>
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
      const result = applyOpenUIInteraction(snapshot.interactive, interaction, snapshot.artifact, now)
      if (result.ignored && !result.submitted) return

      snapshot = { ...snapshot, interactive: result.state }
      emit()

      if (!result.submitted) return
      const submission = result.submitted
      const onSubmit = options.onSubmit
      if (!onSubmit) return

      // 提交失败不回滚提交记录：避免用户重复点击产生第二次领域写入。
      void Promise.resolve()
        .then(() => onSubmit(submission))
        .then((received) => {
          const feedback = decodePracticeFeedback(received)
          if (!feedback) return
          if (snapshot.status !== 'ready') return
          snapshot = {
            ...snapshot,
            submitFeedback: { componentId: submission.componentId, feedback },
          }
          emit()
        })
        .catch((reason: unknown) => {
          const message =
            reason instanceof Error && reason.message ? reason.message : '提交失败，请稍后重试'
          if (snapshot.status !== 'ready') return
          snapshot = { ...snapshot, submitError: message }
          emit()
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
        raw = await options.resolveArtifact(ref.id)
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
      snapshot = {
        status: 'ready',
        artifact: decoded.artifact,
        interactive: restored.interactive,
        diagnostics: [...decoded.diagnostics, ...restored.diagnostics],
        submitError: null,
        submitFeedback: restored.submitFeedback,
      }
      emit()
    },

    readContext(): ViewTarget | null {
      if (snapshot.status !== 'ready') return null
      return {
        paneId: init.paneId,
        tabId: init.tabId,
        resource: { kind: 'openui', id: snapshot.artifact.artifactId },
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
