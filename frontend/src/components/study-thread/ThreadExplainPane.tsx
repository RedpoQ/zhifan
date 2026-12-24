import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { BookOpen, Cpu, ExternalLink, RefreshCw, StickyNote } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import type { ModelUnavailableReason } from '@/lib/model-guidance'
import { ReadingMicroBlank } from '@/components/study-thread/ReadingMicroBlank'
import { ThreadOpenUICard } from '@/components/study-thread/ThreadOpenUICard'
import { ThreadSourcePane, type SourceJump } from '@/components/study-thread/ThreadSourcePane'
import { StepCard } from '@/components/workspace-host/openui/local-learning'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { MarkdownText } from '@/components/ui/markdown-text'
import {
  ExplainerDegradedNotice,
  ExplainerSummaryDegradedHint,
} from '@/components/workspace-host/ExplainerDegradedNotice'
import { ExplainerSandboxFrame } from '@/components/workspace-host/ExplainerSandboxFrame'
import {
  clampCentralText,
  EXPLAINER_SNAPSHOT_REQUEST_TYPE,
  EXPLAINER_SNAPSHOT_TIMEOUT_MS,
  isMessageFromFrame,
  parseExplainerSnapshotMessage,
  parseExplainerStateMessage,
} from '@/components/workspace-host/explainer-frame-protocol'
import { getArtifact } from '@/lib/clients/artifacts'
import {
  cancelExplainerGeneration,
  isRetryableWithSameKey,
  newExplainerRequestKey,
  resumeExplainerGeneration,
  runExplainerGeneration,
} from '@/lib/study-thread/explainer-generation'
import type { ExplainerPreview, ExplainerSession } from '@/lib/clients/explainer-sessions'
import { listConversationArtifacts, type ConversationArtifactRef } from '@/lib/clients/agent'
import { WORKSPACE_PATH } from '@/lib/routes'
import {
  decodeExplainerArtifact,
  decodeExplainerDegradation,
  dropSummaryDuplicates,
  isDeterministicFallback,
  isExplainerTextCovered,
  LEGACY_FALLBACK_NOTICE,
  type ExplainerArtifact,
} from '@/lib/workspace/explainer-artifact'
import {
  explainerModels,
  modelCapsuleLabel,
  type ExplainerModelRef,
} from '@/lib/study-thread/explainer-models'
import {
  paneContentStore,
  usePaneContent,
  type PaneRetryAction,
} from '@/lib/study-thread/pane-content-state'
import {
  THREAD_SOURCE_COPY,
} from '@/lib/study-thread/thread-source-state'
import {
  threadWorkbenchBridge,
  useArtifactAnchor,
  type CentralArtifactState,
  type CentralExplainerStep,
} from '@/lib/study-thread/thread-workbench-bridge'
import { reportTabTitle } from '@/components/workspace-host/tab-titles'
import { artifactContentRef, openContent, openContentInSplit } from '@/lib/workspace/open-content'
import { agentSession } from '@/lib/agent/session-store'
import { openAgentAndFocus } from '@/lib/chrome/layout-preferences'
import type {
  SourceState,
  StudyThread,
  StudyThreadBundle,
  StudyThreadSourceRef,
} from '@/lib/clients/study-threads'

interface ThreadExplainPaneProps {
  thread: StudyThread
  sourceState: SourceState
  showModelBlocker?: boolean
  onBindSource: (sourceRef: StudyThreadSourceRef | null) => Promise<void>
  savingSource?: boolean
  editingSource?: boolean
  onEditingSourceChange?: (editing: boolean) => void
  /** 追加文本到当前线程笔记；返回 `false` 表示当前笔记未就绪、未能实际写入。 */
  onAppendToNote: (text: string) => boolean | void
  onExplainExcerpt?: (payload: {
    excerpt: string
    sourceTitle: string
  }) => void
  /** 原文对照是否展开。由页面持有：从坑点锚点「回到原文」时页面要能把它打开。 */
  sourceOpen: boolean
  sourceJump?: SourceJump
  onSourceOpenChange: (next: boolean) => void
  onRefreshThread?: () => Promise<void> | void
  modelBlockedReason?: ModelUnavailableReason | null
  modelCapabilityLoading?: boolean
  onOpenNote?: () => void
  /** 仅线程页中央主区同步中央工件上下文给教练；工作区独立标签页不覆盖线程状态。 */
  syncCentralContext?: boolean
  /**
   * 这个线程当前在途的讲解生成（来自 bundle，见 `StudyThreadBundle`）。
   *
   * 面板只**观察**它，不因为它存在就去创建或重发任何请求之外的写：刷新后重新
   * 挂载时，这是「接着看那次生成」的唯一依据。已经结束的生成不会出现在这里。
   */
  inFlightGeneration?: StudyThreadBundle['explainerGeneration']
}

type GenerateOptions = {
  forceInteractive?: boolean
  regenerate?: boolean
  /**
   * 重试同一次点击时要复用的请求键。出错后「重试生成」把同一个键再问一次，
   * 后端据此重放而不是再付一次模型调用；用户重新点生成则不带它，得到新键。
   */
  idempotencyKey?: string
}

function retryActionOf(options: GenerateOptions): PaneRetryAction {
  if (options.forceInteractive) return 'force-interactive'
  if (options.regenerate) return 'regenerate'
  return 'generate'
}

function optionsOfRetry(retry: PaneRetryAction | null): GenerateOptions {
  if (retry === 'force-interactive') return { forceInteractive: true }
  if (retry === 'regenerate') return { regenerate: true }
  return {}
}

/**
 * 生成中先读到的第一段正文（#1230）。
 *
 * 为什么是纯文本：它来自模型还没写完的 JSON，来源、步骤与图解都还没有经过
 * 正式校验，所以这里不画任何受信外壳、不挂 iframe、不写进笔记——只有一段
 * 已经成句的正文，外加「正在写后面的部分」与取消。后端已经把 HTML 标签、
 * 未闭合结构与未经核对的 `[原文 p.X]` 去掉了，这里不再自己解析一遍。
 */
function ExplainerPreviewBlock({
  preview,
  onCancelGenerate,
}: {
  preview: ExplainerPreview | null
  onCancelGenerate?: () => void
}) {
  if (!preview) return null
  return (
    <section
      aria-label="正在生成的讲解"
      data-testid="explainer-live-preview"
      className="mx-auto w-full max-w-[68ch] space-y-2 rounded-card border border-[var(--border-soft)] bg-[var(--surface)] px-4 py-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status" aria-live="polite" className="text-xs text-[var(--secondary)]">
          正在写后面的部分，下面已经可以读
        </p>
        {onCancelGenerate && (
          <button
            type="button"
            data-testid="explainer-live-preview-cancel"
            onClick={onCancelGenerate}
            className="rounded-control px-2 py-1 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
          >
            取消
          </button>
        )}
      </div>
      {preview.title && (
        <h3 className="text-sm font-semibold text-[var(--ink)]" data-testid="explainer-live-preview-title">
          {preview.title}
        </h3>
      )}
      <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink)]">
        {preview.text}
      </p>
    </section>
  )
}

/**
 * 讲解正文的只读渲染：本节讲解与「历史模型」走同一段渲染，所以两者的视觉与
 * 沙箱策略不会漂移。HTML 只在 `sandbox="allow-scripts"`（无 `allow-same-origin`）
 * 的 iframe 里运行。
 */
function ExplainerArticle({
  title,
  complexity,
  html,
  summaryMarkdown,
  fallbackBlocks,
  provenance,
  noMaterial,
  degraded = false,
  degradationReason = null,
  textAlternative = null,
  visualization = null,
  onAppendToNote,
  onRegenerate,
  onCancelGenerate,
  elapsedSeconds = 0,
  iframeRef,
  generating = false,
}: {
  title: string
  complexity: 'interactive' | 'static_card'
  html: string
  summaryMarkdown: string
  fallbackBlocks: { kind: string; text: string }[]
  /** 服务端记录的生成来源；只有认得出的占位来源会被标出来。 */
  provenance: string
  noMaterial: boolean
  degraded?: boolean
  degradationReason?: string | null
  textAlternative?: string | null
  visualization?: ExplainerArtifact['visualization']
  onAppendToNote: (text: string) => void
  onRegenerate?: () => void
  onCancelGenerate?: () => void
  elapsedSeconds?: number
  iframeRef?: RefObject<HTMLIFrameElement | null>
  generating?: boolean
}) {
  const isInteractive = complexity === 'interactive' && Boolean(html.trim())
  const blocks = dropSummaryDuplicates(summaryMarkdown, fallbackBlocks)
  const readingRef = useRef<HTMLDivElement | null>(null)
  const degradedAlternative =
    textAlternative && !isExplainerTextCovered(textAlternative, summaryMarkdown, blocks)
      ? textAlternative
      : null

  function focusDegradedReading() {
    const node = readingRef.current
    if (!node) return
    node.focus()
    if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'start' })
  }

  return (
    <article
      className={
        isInteractive
          ? 'mx-auto w-full min-w-0 max-w-[56rem] space-y-4'
          : 'mx-auto w-full max-w-[68ch] space-y-4'
      }
      data-degraded={degraded ? 'true' : 'false'}
      data-visualization-needed={
        visualization ? String(visualization.needed) : undefined
      }
      data-visualization-genre={visualization?.genre}
      data-visualization-medium={visualization?.medium}
    >
      {generating && (
        <div
          role="status"
          aria-live="polite"
          data-testid="explainer-regenerating"
          className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
        >
          <span>
            正在生成新版本，当前讲解保留到新版本返回
            {elapsedSeconds > 0 ? ` · 已用 ${elapsedSeconds}s` : ''}…
          </span>
          {onCancelGenerate && (
            <button
              type="button"
              data-testid="explainer-cancel-generate"
              onClick={onCancelGenerate}
              className="rounded-control px-2 py-1 text-xs font-medium text-[var(--ink)] hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            >
              取消
            </button>
          )}
        </div>
      )}

      <ExplainerDegradedNotice
        reason={degradationReason}
        degraded={degraded}
        textAlternative={degradedAlternative}
        testId="explainer-degraded"
        onContinueReading={degraded ? focusDegradedReading : undefined}
        onRegenerate={onRegenerate}
        regenerating={generating}
      />

      {isInteractive && (
        <ExplainerSandboxFrame
          ref={iframeRef}
          title={title}
          html={html}
          testId="explainer-frame"
        />
      )}

      <div
        ref={readingRef}
        tabIndex={-1}
        data-testid="explainer-reading-body"
        className="group relative mx-auto w-full max-w-[68ch] rounded-card py-1 focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
      >
        <div className="flex items-start justify-between gap-2">
          <h3 className="text-base font-semibold text-[var(--ink)]">{title}</h3>
          {!isInteractive && (
            <button
              type="button"
              onClick={() => onAppendToNote(`【${title}】\n${summaryMarkdown}`)}
              className="inline-flex min-h-11 shrink-0 items-center whitespace-nowrap rounded-control px-3 py-1 text-xs font-medium text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] sm:min-h-8"
            >
              记入笔记
            </button>
          )}
        </div>
        {noMaterial && (
          <p
            className="mt-2 border-l-2 border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
            data-testid="explainer-no-material"
          >
            {THREAD_SOURCE_COPY.freeTopicExplainerNotice}
          </p>
        )}
        {isDeterministicFallback(provenance) && (
          <p
            className="mt-2 border-l-2 border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
            data-testid="explainer-legacy-fallback"
          >
            {LEGACY_FALLBACK_NOTICE}
          </p>
        )}
        <ExplainerSummaryDegradedHint
          reason={degradationReason}
          degraded={degraded}
          testId="explainer-summary-degraded-hint"
        />
        <MarkdownText
          className="mt-3 space-y-2 break-words text-sm leading-relaxed text-[var(--ink)]"
          text={summaryMarkdown}
        />
        {blocks.length === 0 && <ReadingMicroBlank text={summaryMarkdown} />}
      </div>

      {blocks.length > 0 && (
        <div className="mx-auto w-full max-w-[68ch] border-t border-[var(--border-soft)] pt-3">
          <StepCard count={blocks.length}>
            {(index) => {
              const block = blocks[index]
              return (
                <div key={index} className="rounded-control px-2 py-2">
                  <MarkdownText
                    className="min-w-0 space-y-1 break-words text-sm leading-relaxed text-[var(--secondary)]"
                    text={block.text}
                  />
                  <ReadingMicroBlank text={block.text} />
                </div>
              )
            }}
          </StepCard>
        </div>
      )}
    </article>
  )
}

/** 选中历史模型时的读取结果：键不同就是还没读到这一份。 */
type SelectedModelRead =
  | { status: 'loading' }
  | { status: 'ready'; artifact: ExplainerArtifact }
  /** `kind: 'openui'`：交互卡，交给 OpenUI 渲染器，不走讲解解码。 */
  | { status: 'openui'; artifactId: string }
  | { status: 'failed'; message: string }

export function ThreadExplainPane({
  thread,
  sourceState,
  showModelBlocker = false,
  onBindSource,
  savingSource = false,
  editingSource,
  onEditingSourceChange,
  onAppendToNote,
  onExplainExcerpt,
  sourceOpen,
  sourceJump,
  onSourceOpenChange,
  onRefreshThread,
  modelBlockedReason = null,
  modelCapabilityLoading = false,
  onOpenNote,
  syncCentralContext = false,
  inFlightGeneration = null,
}: ThreadExplainPaneProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const [openSourceForBindingLocal, setOpenSourceForBindingLocal] = useState(false)
  const [savingSourceLocal, setSavingSourceLocal] = useState(false)
  const openSourceForBinding = editingSource ?? openSourceForBindingLocal
  const setOpenSourceForBinding = useCallback(
    (next: boolean) => {
      if (onEditingSourceChange) onEditingSourceChange(next)
      else setOpenSourceForBindingLocal(next)
    },
    [onEditingSourceChange],
  )
  const effectiveSavingSource = savingSource || savingSourceLocal
  // 讲解**不依赖**资料：没有绑定学习单元时走后端「无资料模式」（一般知识讲解，
  // 返回里带 materialScope: 'none'）。资料是可选增强，不是前置条件
  // （PRODUCT_DEFINITION DEF-03 / PRD P0-01）。
  const hasMaterial = sourceState.status !== 'none'
  // 内容相位、内容与失败原因只有一份，归 `paneContentStore`：线程页顶部标签、
  // 本 pane、工作区里的同一线程标签读的是同一个快照（#189）。
  const pane = usePaneContent(thread.id).explain
  const explainer = pane.explainer
  const generating = pane.phase === 'generating'
  const loading = pane.phase === 'loading'
  const paneFailure = pane.failure
  // 生成中已经可读的第一段正文（#1230）。它只在没有已发布讲解可显示时才画：
  // 换新版本时旧的正文仍然是这一屏的主内容，预览是「第一次生成」时的填空，
  // 不是叠加在旧正文上的一段。
  const preview = pane.preview
  const modelFailure = paneFailure?.kind === 'model' ? paneFailure : null
  const messageFailure = paneFailure?.kind === 'message' ? paneFailure : null
  const modelBlockReason: ModelUnavailableReason | null =
    modelFailure?.reason === 'no_credential' && modelBlockedReason === 'credential_unreadable'
      ? 'credential_unreadable'
      : modelFailure?.reason ?? modelBlockedReason ?? null
  const modelBlocked = modelBlockReason !== null
  const modelPending = modelCapabilityLoading && !modelBlocked

  /**
   * 会话里出现过的讲解 artifact（只读引用）；只有一份时不显示胶囊条。
   * 结果连同它属于哪个会话：换线程后旧会话的引用不会冒充成这一节的模型。
   */
  const [refsState, setRefsState] = useState<{
    conversationId: string
    refs: ConversationArtifactRef[]
  } | null>(null)
  /**
   * 「建模理解里显示哪一份工件」不是本组件的局部状态：右栏图解入口、这里的
   * 模型胶囊和「回到本节讲解」写的是同一份（`threadWorkbenchBridge`，按线程分键）。
   * 空 = 本节讲解。
   */
  const selectedArtifactId = useArtifactAnchor(thread.id)
  const setSelectedArtifactId = useCallback(
    (next: string | null) => threadWorkbenchBridge.setArtifactAnchor(thread.id, next),
    [thread.id],
  )
  const [selectedRead, setSelectedRead] = useState<{ key: string; read: SelectedModelRead } | null>(
    null,
  )
  const [selectedReloadSeq, setSelectedReloadSeq] = useState(0)

  // 会话里的讲解 artifact 引用：只读、失败不影响本节讲解。
  useEffect(() => {
    const conversationId = thread.conversationId
    if (!conversationId) return
    const controller = new AbortController()
    listConversationArtifacts(conversationId, controller.signal)
      .then((refs) => {
        if (controller.signal.aborted) return
        setRefsState({ conversationId, refs })
      })
      .catch(() => {
        // 读不到引用就不显示胶囊条；本节讲解照常可用，不弹错。
        if (controller.signal.aborted) return
        setRefsState({ conversationId, refs: [] })
      })
    return () => {
      controller.abort()
    }
  }, [thread.conversationId])

  const conversationRefs =
    refsState && refsState.conversationId === thread.conversationId ? refsState.refs : []

  const containerRef = useRef<HTMLDivElement | null>(null)
  const mainIframeRef = useRef<HTMLIFrameElement | null>(null)
  const selectedIframeRef = useRef<HTMLIFrameElement | null>(null)
  const savedScrollRef = useRef<{ target: HTMLElement | Window; top: number } | null>(null)
  const prevShowingSelectedRef = useRef(false)
  const onAppendToNoteRef = useRef(onAppendToNote)
  /** 恢复路径要用最新的刷新回调，但只在换线程时重新接一次。 */
  const onRefreshThreadRef = useRef(onRefreshThread)
  const pendingSnapshotRef = useRef<{ requestId: string; timer: number } | null>(null)
  const generateAbortRef = useRef<AbortController | null>(null)
  /** 本轮生成的会话；取消时要拿它的 id 去取消后端那次尝试。 */
  const sessionRef = useRef<ExplainerSession | null>(null)
  const snapshotSeqRef = useRef(0)
  const [generateStartedAt, setGenerateStartedAt] = useState<number | null>(null)
  const [nowTick, setNowTick] = useState<number>(0)
  const [snapshotNotice, setSnapshotNotice] = useState<{
    key: string
    kind: 'requesting' | 'saved' | 'unavailable' | 'write-failed'
  } | null>(null)
  const [mainStepState, setMainStepState] = useState<{
    key: string
    step: CentralExplainerStep
  } | null>(null)
  const [selectedStepState, setSelectedStepState] = useState<{
    key: string
    step: CentralExplainerStep
  } | null>(null)

  useLayoutEffect(() => {
    onAppendToNoteRef.current = onAppendToNote
    onRefreshThreadRef.current = onRefreshThread
  }, [onAppendToNote, onRefreshThread])

  const doc = explainer?.artifact.document
  const mainDegradation = decodeExplainerDegradation(doc)
  const currentModelId = explainer?.artifact.artifactId ?? null
  const models: ExplainerModelRef[] = explainerModels(
    conversationRefs,
    currentModelId
      ? { artifactId: currentModelId, title: doc?.title ?? explainer?.artifact.title ?? '' }
      : null,
  )
  const activeModelId = selectedArtifactId ?? currentModelId
  const showingSelected = Boolean(selectedArtifactId && selectedArtifactId !== currentModelId)
  const selectedState =
    selectedRead && selectedRead.key === selectedArtifactId ? selectedRead.read : null
  const isInteractive = Boolean(doc && doc.complexity === 'interactive' && doc.html.trim())
  const activeInteractive = showingSelected
    ? Boolean(
        selectedState?.status === 'ready' &&
          selectedState.artifact.complexity === 'interactive' &&
          selectedState.artifact.html.trim(),
      )
    : isInteractive
  const mainFrameKey = doc
    ? `current:${currentModelId ?? thread.id}@${explainer?.artifact.revision ?? 0}:${isInteractive ? 'i' : 's'}`
    : 'current:none'
  const selectedFrameKey =
    showingSelected && selectedState?.status === 'ready'
      ? `selected:${selectedState.artifact.artifactId}@${selectedState.artifact.revision}:${activeInteractive ? 'i' : 's'}`
      : 'selected:none'
  const activeFrameKey = showingSelected && selectedState?.status === 'ready' ? selectedFrameKey : mainFrameKey
  const mainExplainerStep = mainStepState?.key === mainFrameKey ? mainStepState.step : null
  const selectedExplainerStep =
    selectedStepState?.key === selectedFrameKey ? selectedStepState.step : null
  const activeSnapshotNotice =
    snapshotNotice && snapshotNotice.key === activeFrameKey ? snapshotNotice.kind : null

  const selectedRefTitle =
    selectedState?.status === 'ready'
      ? selectedState.artifact.title
      : conversationRefs.find((ref) => ref.artifactId === selectedArtifactId)?.title?.trim() ||
        '已选图解'

  const centralArtifact: CentralArtifactState | null = (() => {
    if (showingSelected) {
      if (selectedState?.status === 'ready') {
        return {
          artifactId: selectedState.artifact.artifactId,
          revision: selectedState.artifact.revision,
          title: clampCentralText(selectedState.artifact.title.trim() || '已选图解', 200),
          kind: 'interactive_html',
          summary: selectedState.artifact.summaryMarkdown.trim()
            ? clampCentralText(selectedState.artifact.summaryMarkdown.trim(), 4000)
            : null,
          currentStep: selectedExplainerStep,
          interaction: null,
        }
      }
      if (selectedState?.status === 'openui') {
        return {
          artifactId: selectedState.artifactId,
          revision: null,
          title: clampCentralText(selectedRefTitle.trim() || '交互卡片', 200),
          kind: 'openui',
          summary: null,
          currentStep: null,
          interaction: null,
        }
      }
    }
    if (!doc || !currentModelId) return null
    return {
      artifactId: currentModelId,
      revision: explainer?.artifact.revision ?? null,
      title: clampCentralText((doc.title || explainer?.artifact.title || '讲解').trim() || '讲解', 200),
      kind: 'interactive_html',
      summary: doc.summaryMarkdown.trim()
        ? clampCentralText(doc.summaryMarkdown.trim(), 4000)
        : null,
      currentStep: mainExplainerStep,
      interaction: null,
    }
  })()
  const centralArtifactRef = useRef<CentralArtifactState | null>(centralArtifact)

  useLayoutEffect(() => {
    centralArtifactRef.current = centralArtifact
  }, [centralArtifact])

  useLayoutEffect(() => {
    const wasShowing = prevShowingSelectedRef.current
    prevShowingSelectedRef.current = showingSelected
    if (!wasShowing && showingSelected) {
      const node = containerRef.current
      let parent: HTMLElement | null = node?.parentElement ?? null
      while (parent) {
        const overflowY = window.getComputedStyle(parent).overflowY
        if (overflowY === 'auto' || overflowY === 'scroll') {
          savedScrollRef.current = { target: parent, top: parent.scrollTop }
          return
        }
        parent = parent.parentElement
      }
      savedScrollRef.current = { target: window, top: window.scrollY }
    } else if (wasShowing && !showingSelected && savedScrollRef.current) {
      const saved = savedScrollRef.current
      savedScrollRef.current = null
      const restore = () => {
        if (saved.target instanceof Window) {
          saved.target.scrollTo({ top: saved.top })
        } else {
          saved.target.scrollTop = saved.top
        }
      }
      if (typeof window.requestAnimationFrame === 'function') {
        window.requestAnimationFrame(restore)
      } else {
        restore()
      }
    }
  }, [showingSelected])

  useEffect(() => {
    if (!syncCentralContext || !thread.id) return
    threadWorkbenchBridge.setCentralWorkbench(thread.id, {
      tab: 'explainer',
      artifact: centralArtifact,
    })
  }, [centralArtifact, syncCentralContext, thread.id])

  useLayoutEffect(() => {
    function handleMessage(event: MessageEvent) {
      const fromSelected = isMessageFromFrame(event, selectedIframeRef.current)
      const fromMain = isMessageFromFrame(event, mainIframeRef.current)
      if (!fromSelected && !fromMain) return
      const state = parseExplainerStateMessage(event.data)
      if (state) {
        const nextStep = {
          step: state.step,
          total: state.total,
          label: state.label,
          text: state.text,
          page: state.page,
        }
        if (fromSelected) {
          setSelectedStepState({ key: selectedFrameKey, step: nextStep })
        } else {
          setMainStepState({ key: mainFrameKey, step: nextStep })
        }
        const selectedOwnsCentral = showingSelected && selectedState?.status === 'ready'
        if (
          syncCentralContext &&
          thread.id &&
          centralArtifactRef.current &&
          ((fromSelected && selectedOwnsCentral) || (fromMain && !selectedOwnsCentral))
        ) {
          threadWorkbenchBridge.setCentralWorkbench(thread.id, {
            tab: 'explainer',
            artifact: { ...centralArtifactRef.current, currentStep: nextStep },
          })
        }
        return
      }
      const parsed = parseExplainerSnapshotMessage(event.data)
      if (!parsed) return
      const targetKey = fromSelected ? selectedFrameKey : mainFrameKey
      const pending = pendingSnapshotRef.current
      if (parsed.requestId !== null) {
        // 带 requestId 的响应必须匹配当前在途请求，忽略超时或已被覆盖的旧消息。
        if (!pending || pending.requestId !== parsed.requestId) return
      }
      if (pending) {
        window.clearTimeout(pending.timer)
        pendingSnapshotRef.current = null
      }
      const written = onAppendToNoteRef.current(parsed.summary) !== false
      setSnapshotNotice({ key: targetKey, kind: written ? 'saved' : 'write-failed' })
    }
    window.addEventListener('message', handleMessage)
    return () => {
      window.removeEventListener('message', handleMessage)
      if (pendingSnapshotRef.current) {
        window.clearTimeout(pendingSnapshotRef.current.timer)
        pendingSnapshotRef.current = null
      }
      // 切换模型/iframe 时清除上一模型的提示与在途 requesting，避免 A→B→A 复现旧状态或永久禁用按钮。
      setSnapshotNotice((prev) => (prev && prev.key === activeFrameKey ? null : prev))
    }
  }, [activeFrameKey, mainFrameKey, selectedFrameKey, selectedState?.status, showingSelected, syncCentralContext, thread.id])

  // 选中的工件（右栏入口或胶囊选中）：只有它是真实存在的 artifact 时才去读；
  // 读失败说清楚。渲染器按 `kind` 分派：`openui` 交 OpenUI，其余交讲解解码器。
  useEffect(() => {
    if (!selectedArtifactId || selectedArtifactId === currentModelId) return
    const controller = new AbortController()
    const key = selectedArtifactId
    getArtifact(key, controller.signal)
      .then((raw) => {
        if (controller.signal.aborted) return
        // `kind` 与渲染器一一对应（`RENDERER_KINDS`），所以这是分派，不是第二套解码。
        if (raw.kind === 'openui') {
          setSelectedRead({ key, read: { status: 'openui', artifactId: key } })
          return
        }
        const decoded = decodeExplainerArtifact(raw)
        setSelectedRead({
          key,
          read: decoded.ok
            ? { status: 'ready', artifact: decoded.artifact }
            : { status: 'failed', message: decoded.detail },
        })
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        setSelectedRead({
          key,
          read: {
            status: 'failed',
            message:
              reason instanceof Error && reason.message
                ? reason.message
                : '读取这个模型失败，请稍后重试。',
          },
        })
      })
    return () => {
      controller.abort()
    }
  }, [selectedArtifactId, currentModelId, selectedReloadSeq])

  /**
   * 这一次生成的身份：谁发起、属于哪个线程、用哪个请求键。
   *
   * 单独一个 ref 而不是散在几处，是为了让三件事都有唯一的判据：
   * 取消只能落在这一次上；第二次生成必须让第一次的回调失效；换线程后旧结果
   * 不许写进新线程的面板。
   */
  const attemptRef = useRef<{
    token: number
    threadId: string
    idempotencyKey: string
    sessionId: string | null
  } | null>(null)
  const attemptSeqRef = useRef(0)
  /** 恢复轮询的 controller：换线程或新生成时它必须失效，旧结果不许覆盖新的。 */
  const resumeAbortRef = useRef<AbortController | null>(null)
  /** 已取消但 start 还没回来：等 id 到了再精确取消，不能靠猜。 */
  const cancelPendingRef = useRef<string | null>(null)
  /**
   * 上一次的结果**未知**时，记下那个动作与请求键，供「重试生成」复用。
   *
   * 只有未知才记：超时、连不上后端、IPC 中断意味着后端可能已经生成了，只是答复
   * 没回来，同键重发让它重放已发布的结果，不会多付一次模型调用。会话已经明确
   * 失败/中断/取消时不记——那个键已经被一个结论占用，同键再问只会原样重放那条
   * 失败，用户点了重试却看到同一条错误。重试明确失败必须是一次新的尝试。
   */
  const failedAttemptRef = useRef<{ key: string; action: PaneRetryAction } | null>(null)

  /** 每一次生成尝试的序号：用来判断一个异步回调是否还属于当前这一次。 */
  const beginAttempt = useCallback(
    (idempotencyKey: string) => {
      attemptSeqRef.current += 1
      const attempt = {
        token: attemptSeqRef.current,
        threadId: thread.id,
        idempotencyKey,
        sessionId: null as string | null,
      }
      attemptRef.current = attempt
      return attempt
    },
    [thread.id],
  )

  /** 这个回调是否仍然属于「当前这一次」生成；切换/取消/新生成之后都不是。 */
  const attemptIsCurrent = useCallback(
    (token: number, forThreadId: string) =>
      attemptRef.current?.token === token && forThreadId === thread.id,
    [thread.id],
  )

  async function handleGenerate(options: GenerateOptions = {}) {
    if (paneContentStore.read(thread.id).explain.phase === 'generating') return
    const retry = retryActionOf(options)
    // 新生成让恢复轮询和上一条取消意图都失效：它们观察的是另一次尝试。
    resumeAbortRef.current?.abort()
    resumeAbortRef.current = null
    cancelPendingRef.current = null
    generateAbortRef.current?.abort()
    const controller = new AbortController()
    generateAbortRef.current = controller
    // 每次点击都是一个新的请求键；重试同一次点击要复用同一个键，后端才认得出
    // 「这是那一次的第二次询问」而不是「又来了一件新活」。
    const remembered = failedAttemptRef.current
    const idempotencyKey =
      options.idempotencyKey
      ?? (remembered && remembered.action === retry ? remembered.key : newExplainerRequestKey())
    failedAttemptRef.current = null
    const attempt = beginAttempt(idempotencyKey)
    const startedAt = Date.now()
    setGenerateStartedAt(startedAt)
    setNowTick(startedAt)
    paneContentStore.beginExplainerGeneration(thread.id)
    try {
      const res = await runExplainerGeneration(
        {
          studyThreadId: thread.id,
          forceInteractive: options.forceInteractive,
          regenerate: options.regenerate,
          idempotencyKey,
        },
        {
          signal: controller.signal,
          onPreview: (next) => {
            if (!attemptIsCurrent(attempt.token, thread.id)) return
            paneContentStore.setExplainerPreview(thread.id, next)
          },
          onSession: (session) => {
            if (session.sessionId && cancelPendingRef.current === idempotencyKey) {
              // 取消比会话 id 先到：现在 id 有了，按它精确取消那一次。猜「最近
              // 一次」会取消掉别人刚发起的更新，只有这个 id 是我们自己那一次。
              cancelPendingRef.current = null
              cancelExplainerGeneration(session.sessionId).catch(() => {
                paneContentStore.failExplainer(
                  thread.id,
                  new Error('取消没能送达，请重试。'),
                  'generate',
                )
              })
              return
            }
            if (!attemptIsCurrent(attempt.token, thread.id)) return
            if (session.sessionId) attempt.sessionId = session.sessionId
            sessionRef.current = session
          },
        },
      )
      if (controller.signal.aborted) return
      if (!attemptIsCurrent(attempt.token, thread.id)) return
      // 新版本就是本节讲解：回到「本节讲解」，不要停在旧模型上。
      setSelectedArtifactId(null)
      paneContentStore.resolveExplainerGeneration(thread.id, res)
      // 讲解同时是普通练习目标（#782）：生成后让宿主重读线程 bundle，
      // `explainerState` 才会从空变成 ready，「巩固测验」才挂题包窗格。
      // 刷新失败不抹掉已经生成的讲解，保持成功状态。
      try {
        await onRefreshThread?.()
      } catch {
        // 刷新失败不影响本次生成结果。
      }
    } catch (reason: unknown) {
      if (controller.signal.aborted) return
      const awaitingCancelledId = cancelPendingRef.current === idempotencyKey
      if (awaitingCancelledId) {
        // 取消时还没有 id，而这次请求自己失败了：没有可取消的东西，也不能把
        // 「取消」当成结果报出去——把真实失败交给面板。
        cancelPendingRef.current = null
      }
      if (!attemptIsCurrent(attempt.token, thread.id) && !awaitingCancelledId) return
      // 失败保留上一次的讲解。结果未知才复用这个键；后端已明确作答就换新键，
      // 否则重试只会重放同一条失败。
      failedAttemptRef.current = isRetryableWithSameKey(reason)
        ? { key: idempotencyKey, action: retry }
        : null
      paneContentStore.failExplainer(thread.id, reason, retry)
    } finally {
      if (generateAbortRef.current === controller) {
        generateAbortRef.current = null
        sessionRef.current = null
        setGenerateStartedAt(null)
      }
    }
  }

  function handleCancelGenerate() {
    // 取消只落在**这一次**生成上：按会话 id，不按绑定。按绑定会取消掉另一个窗口
    // 里刚发起的那次更新，而用户点的是自己屏幕上这一次。
    //
    // 还不知道 id 时（刚点完、start 还没回来）不能靠猜：先认下这次点击已经取消，
    // 等 start 返回后按那次返回的 id 精确取消（见下面的 settle）。
    resumeAbortRef.current?.abort()
    resumeAbortRef.current = null
    const attempt = attemptRef.current
    attemptRef.current = null
    sessionRef.current = null
    const sessionId = attempt?.sessionId
    if (sessionId) {
      cancelExplainerGeneration(sessionId).catch(() => {
        // 取消失败不是「已取消」：把真实状态交回面板，别让学习者以为停了。
        paneContentStore.failExplainer(thread.id, new Error('取消没能送达，请重试。'), 'generate')
      })
      generateAbortRef.current?.abort()
      generateAbortRef.current = null
    } else if (attempt) {
      // 还不知道这次请求的会话 id：不猜、也不 abort。让 start 自己返回，拿到它
      // 返回的 id 再精确取消（见 onSession）。abort 会让一次已经落库的请求失去
      // 唯一能用来取消它的线索。
      cancelPendingRef.current = attempt.idempotencyKey
    } else {
      generateAbortRef.current?.abort()
      generateAbortRef.current = null
    }
    setGenerateStartedAt(null)
    paneContentStore.cancelExplainerGeneration(thread.id)
  }

  /**
   * 重新挂载时继续观察一次在途生成（刷新、切走再回来、第二个窗口）。
   *
   * 依据只有一个：bundle 说这个线程有在途尝试。没有就什么都不做——一次普通
   * 挂载不该产生任何请求，更不该替用户开一次生成（DEF-07）。已经结束的生成也
   * 不走这里：它的产物由正常的讲解读接口给出。
   */
  const inFlightSessionId = inFlightGeneration?.sessionId ?? null
  const inFlightStartedAt = inFlightGeneration?.startedAt ?? null

  useEffect(() => {
    if (!inFlightSessionId) return
    if (paneContentStore.read(thread.id).explain.phase === 'generating') return
    const startedAt = Date.parse(inFlightStartedAt ?? '') || Date.now()
    paneContentStore.beginExplainerGeneration(thread.id)
    const controller = new AbortController()
    resumeAbortRef.current?.abort()
    resumeAbortRef.current = controller
    const attempt = beginAttempt(`resume:${inFlightSessionId}`)
    attempt.sessionId = inFlightSessionId
    resumeExplainerGeneration(
      inFlightSessionId,
      { studyThreadId: thread.id },
      {
        signal: controller.signal,
        onPreview: (next) => {
          if (!attemptIsCurrent(attempt.token, thread.id)) return
          paneContentStore.setExplainerPreview(thread.id, next)
        },
        onSession: (session) => {
          if (session.state === 'running') {
            setGenerateStartedAt(startedAt)
            setNowTick(startedAt)
          }
          if (!attemptIsCurrent(attempt.token, thread.id)) return
          if (session.sessionId) attempt.sessionId = session.sessionId
          sessionRef.current = session
        },
      },
    )
      .then(async (res) => {
        if (controller.signal.aborted) return
        if (!attemptIsCurrent(attempt.token, thread.id)) return
        sessionRef.current = null
        setGenerateStartedAt(null)
        setSelectedArtifactId(null)
        paneContentStore.resolveExplainerGeneration(thread.id, res)
        try {
          await onRefreshThreadRef.current?.()
        } catch {
          // 刷新线程失败不影响已经恢复出来的讲解。
        }
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return
        if (!attemptIsCurrent(attempt.token, thread.id)) return
        sessionRef.current = null
        setGenerateStartedAt(null)
        paneContentStore.failExplainer(thread.id, reason, 'generate')
      })
    return () => {
      controller.abort()
    }
    // 依赖稳定的标量而不是父组件每次 render 新建的对象：否则父组件一重渲染，
    // 这次恢复就会被中止，生成中的面板无故回到空态。
  }, [
    inFlightSessionId,
    inFlightStartedAt,
    thread.id,
    setSelectedArtifactId,
    beginAttempt,
    attemptIsCurrent,
  ])

  useEffect(() => {
    if (!generating || generateStartedAt === null) return
    const timer = window.setInterval(() => setNowTick(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [generating, generateStartedAt])

  const elapsedSeconds =
    generating && generateStartedAt !== null
      ? Math.max(0, Math.floor((nowTick - generateStartedAt) / 1000))
      : 0

  function handleSnapshotToNote() {
    if (!activeInteractive) return
    if (pendingSnapshotRef.current) {
      window.clearTimeout(pendingSnapshotRef.current.timer)
      pendingSnapshotRef.current = null
    }
    const targetFrame =
      showingSelected && selectedState?.status === 'ready'
        ? selectedIframeRef.current
        : mainIframeRef.current
    const frameWindow = targetFrame?.contentWindow ?? null
    if (!frameWindow) {
      setSnapshotNotice({ key: activeFrameKey, kind: 'unavailable' })
      return
    }
    snapshotSeqRef.current += 1
    const requestId = `explainer-snapshot-${snapshotSeqRef.current}`
    const keyAtRequest = activeFrameKey
    const timer = window.setTimeout(() => {
      if (pendingSnapshotRef.current?.requestId !== requestId) return
      pendingSnapshotRef.current = null
      setSnapshotNotice({ key: keyAtRequest, kind: 'unavailable' })
    }, EXPLAINER_SNAPSHOT_TIMEOUT_MS)
    pendingSnapshotRef.current = { requestId, timer }
    setSnapshotNotice({ key: keyAtRequest, kind: 'requesting' })
    try {
      // 沙箱 iframe 为不透明来源（origin === 'null'），目标 origin 必须使用 '*'，
      // 返回消息时通过 `event.source === iframe.contentWindow` 与 `requestId` 校验来源与新鲜度。
      frameWindow.postMessage(
        { type: EXPLAINER_SNAPSHOT_REQUEST_TYPE, requestId },
        '*',
      )
    } catch {
      window.clearTimeout(timer)
      pendingSnapshotRef.current = null
      setSnapshotNotice({ key: keyAtRequest, kind: 'unavailable' })
    }
  }

  async function handleSourceBound(nextRef: StudyThreadSourceRef | null) {
    setSavingSourceLocal(true)
    try {
      await onBindSource(nextRef)
      if (openSourceForBinding && nextRef) {
        setOpenSourceForBinding(false)
        onSourceOpenChange(false)
      }
    } finally {
      setSavingSourceLocal(false)
    }
  }

  // 已生成的讲解以返回的标记为准（用户刚绑上资料时，缓存里仍是旧的无资料讲解）；
  // 还没生成时，用线程当前是否绑定资料判断。
  const noMaterial = doc ? doc.materialScope === 'none' : !hasMaterial
  const showSourceToggle = hasMaterial || sourceOpen
  const showTopToolbar =
    showSourceToggle || (!sourceOpen && (Boolean(doc) || activeInteractive))

  return (
    <div
      ref={containerRef}
      className={`mx-auto w-full min-w-0 space-y-4 ${
        showingSelected ? 'max-w-[96rem]' : activeInteractive ? 'max-w-[56rem]' : 'max-w-[68ch]'
      }`}
    >
      {showTopToolbar && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
          <div className="flex flex-wrap items-center gap-2">
            {showSourceToggle && (
              <Button
                type="button"
                variant={sourceOpen ? 'secondary' : 'ghost'}
                aria-expanded={sourceOpen}
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                onClick={() => {
                  if (sourceOpen) {
                    onSourceOpenChange(false)
                    setOpenSourceForBinding(false)
                  } else {
                    onSourceOpenChange(true)
                  }
                }}
              >
                <Icon icon={BookOpen} className="h-5 w-5" />
                {sourceOpen ? '收起原文对照' : '原文对照'}
              </Button>
            )}
            {/* 原文对照展开时讲解仍在下面：对照，而不是切换掉讲解。 */}
            {!sourceOpen && doc && !isInteractive && !modelBlocked && !modelPending && (
              <Button
                type="button"
                variant="ghost"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={generating}
                onClick={() => void handleGenerate({ forceInteractive: true })}
              >
                <Icon icon={Cpu} className="h-5 w-5" />
                转为可交互演示
              </Button>
            )}
            {!sourceOpen && doc && !modelBlocked && !modelPending && (
              <Button
                type="button"
                variant="ghost"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={generating}
                onClick={() => void handleGenerate({ regenerate: true })}
              >
                <Icon icon={RefreshCw} className="h-5 w-5" />
                重新生成
              </Button>
            )}
          </div>
          {!sourceOpen && activeInteractive && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
              disabled={activeSnapshotNotice === 'requesting'}
              aria-busy={activeSnapshotNotice === 'requesting'}
              onClick={handleSnapshotToNote}
            >
              <Icon icon={StickyNote} className="h-5 w-5" />
              {activeSnapshotNotice === 'requesting' ? '正在读取当前步骤…' : '记录当前步骤到本线程笔记'}
            </Button>
          )}
        </div>
      )}

      {!sourceOpen && activeInteractive && (showingSelected ? selectedExplainerStep : mainExplainerStep) && (
        <p
          aria-live="polite"
          data-testid="explainer-step-readout"
          className="text-xs text-[var(--secondary)]"
        >
          {(() => {
            const step = showingSelected ? selectedExplainerStep : mainExplainerStep
            if (!step) return null
            return `步骤 ${step.step} / ${step.total} · ${step.label}`
          })()}
        </p>
      )}
      {!sourceOpen &&
        (activeSnapshotNotice === 'saved' ||
          activeSnapshotNotice === 'unavailable' ||
          activeSnapshotNotice === 'write-failed') && (
          <p
            role="status"
            aria-live="polite"
            data-testid="explainer-snapshot-notice"
            data-snapshot-state={activeSnapshotNotice}
            className="border-l-2 border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
          >
            {activeSnapshotNotice === 'saved'
              ? '已将当前步骤记入本线程笔记。'
              : activeSnapshotNotice === 'write-failed'
                ? '已读取当前步骤，但本线程笔记尚未就绪，未能写入笔记；请打开笔记确认后再试。'
                : '当前演示未返回实时状态，未写入笔记；请稍后重试。'}
          </p>
        )}

      {!sourceOpen && !modelBlocked && !modelPending && (
        <div className="flex flex-wrap items-center gap-2" data-testid="explain-coach-quick-actions">
          <span className="mr-1 text-xs text-[var(--muted)]">问教练：</span>
          {[
            ...(explainer || showingSelected
              ? [{ label: '换种直觉讲', prompt: `关于「${thread.title || thread.problemStatement}」，能换一个更直观的例子或类比再讲一遍吗？` }]
              : []),
            { label: '举个边界反例', prompt: `关于「${thread.title || thread.problemStatement}」，最容易混淆的边界情况或反例是什么？` },
            { label: '带我推一遍', prompt: `能一步步带我从头推导一遍「${thread.title || thread.problemStatement}」吗？每步只问我一个问题。` },
          ].map((item) => (
            <button
              key={item.label}
              type="button"
              onClick={() => {
                agentSession.setDraft(item.prompt)
                openAgentAndFocus()
              }}
              className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1 text-xs text-[var(--secondary)] transition-colors hover:border-[var(--primary)]/40 hover:bg-[var(--brand-blue-soft)] hover:text-[var(--primary)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
            >
              {item.label}
            </button>
          ))}
        </div>
      )}

      {modelFailure && (
        <div
          role="alert"
          data-testid="explainer-failure"
          data-failure-kind="model"
          className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs text-[var(--secondary)]"
        >
          <ModelGuidance reason={modelBlockReason ?? modelFailure.reason} forExplanation={showModelBlocker} />
        </div>
      )}

      {!modelFailure && modelBlockReason && (
        <div
          data-testid="explainer-model-blocked"
          className="space-y-2 rounded-card border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs text-[var(--secondary)]"
        >
          <ModelGuidance reason={modelBlockReason} forExplanation={showModelBlocker} />
        </div>
      )}

      {messageFailure && (
        <div
          role="alert"
          data-testid="explainer-failure"
          data-failure-kind="message"
          className="space-y-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          <p>{messageFailure.message}</p>
          {/* 没有可保留的旧内容时，下面的空状态主按钮就是重试入口，不重复给第二个。 */}
          {messageFailure.retry && doc && !modelBlocked && (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                disabled={generating}
                onClick={() => void handleGenerate(optionsOfRetry(messageFailure.retry))}
              >
                <Icon icon={RefreshCw} className="h-5 w-5" />
                重试生成
              </Button>
            </div>
          )}
        </div>
      )}

      {sourceOpen && (
        <section
          aria-label="原文对照"
          data-testid="explainer-source-compare"
          className="mx-auto w-full max-w-[68ch] space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-3"
        >
          <p className="text-xs leading-relaxed text-[var(--secondary)]">
            原文对照保留页码/出处定位；讲解在下方继续显示，两者不互相替换。
          </p>
          <ThreadSourcePane
            threadId={thread.id}
            sourceState={sourceState}
            sourceJump={sourceJump}
            savingSource={effectiveSavingSource}
            editingSource={openSourceForBinding}
            onEditingSourceChange={setOpenSourceForBinding}
            onBindSource={handleSourceBound}
            onBindComplete={(nextRef) => {
              if (nextRef) {
                setOpenSourceForBinding(false)
                onSourceOpenChange(false)
              }
            }}
            onBindCancel={() => {
              setOpenSourceForBinding(false)
              onSourceOpenChange(false)
            }}
            onQuoteEvidence={({ evidenceQuote }) => {
              onAppendToNote(`> 原文摘录：${evidenceQuote}`)
            }}
            onExplainExcerpt={(payload) => {
              onExplainExcerpt?.(payload)
            }}
          />
        </section>
      )}

      {/* 多模型胶囊条：只有真的有多份讲解 artifact 时才出现。 */}
      {models.length > 1 && (
        <div
          role="tablist"
          aria-label="本节模型切换"
          data-testid="explainer-model-capsule"
          className="flex flex-wrap items-center gap-1"
        >
          {models.map((model, index) => {
            const active = model.artifactId === activeModelId
            return (
              <button
                key={model.artifactId}
                type="button"
                role="tab"
                aria-selected={active}
                title={model.title || undefined}
                data-testid={`explainer-model-${index + 1}`}
                onClick={() => setSelectedArtifactId(model.artifactId === currentModelId ? null : model.artifactId)}
                className={`min-h-8 max-w-[14rem] shrink-0 truncate whitespace-nowrap rounded-full px-3 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${
                  active
                    ? 'bg-[var(--surface-soft)] font-medium text-[var(--ink)]'
                    : 'text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                }`}
              >
                {modelCapsuleLabel(index + 1, model.title)}
              </button>
            )
          })}
        </div>
      )}

      <ExplainerPreviewBlock
        preview={generating && !showingSelected ? preview : null}
        onCancelGenerate={handleCancelGenerate}
      />

      <div
        data-testid={showingSelected ? 'explainer-split-layout' : undefined}
        className={
          showingSelected
            ? 'grid min-w-0 grid-cols-1 items-start gap-4 xl:grid-cols-2'
            : 'min-w-0 space-y-4'
        }
      >
        <section
          aria-label={showingSelected ? '本节讲解' : undefined}
          data-testid="explainer-primary-pane"
          className={
            showingSelected
              ? 'min-w-0 space-y-3 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-4'
              : 'min-w-0 space-y-4'
          }
        >
          {showingSelected && (
            <div className="flex items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
              <h3 className="text-xs font-semibold text-[var(--ink)]">本节讲解</h3>
            </div>
          )}
          {loading && !doc ? (
            <p className="py-6 text-sm text-[var(--secondary)]">正在读取本节讲解…</p>
          ) : !doc ? (
            <div className="mx-auto w-full max-w-[68ch] space-y-4 py-2">
              {modelBlocked ? (
                <p className="text-sm leading-relaxed text-[var(--secondary)]">
                  <span data-testid="explainer-model-blocked-local">
                    模型暂不可用；可先记下自己的理解，本地笔记与复习不受影响。
                  </span>
                </p>
              ) : noMaterial ? (
                <p className="text-sm leading-relaxed text-[var(--secondary)]">
                  <span data-testid="explainer-no-material">
                    {THREAD_SOURCE_COPY.freeTopicExplainerNotice}
                  </span>
                </p>
              ) : (
                <p className="text-sm leading-relaxed text-[var(--secondary)]">
                  尚未生成 AI 讲解；你可以先展开「原文对照」直接阅读，或在配置模型后生成讲解。
                </p>
              )}
              <div className="flex flex-wrap items-center gap-2">
                {!modelBlocked && !modelPending && (
                  <>
                    <Button
                      type="button"
                      variant="primary"
                      className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                      disabled={generating}
                      onClick={() => void handleGenerate()}
                    >
                      <Icon icon={Cpu} className="h-5 w-5" />
                      {generating
                        ? elapsedSeconds > 0
                          ? `正在生成讲解… 已用 ${elapsedSeconds}s`
                          : '正在生成讲解…'
                        : '生成本节讲解'}
                    </Button>
                    {generating && (
                      <Button
                        type="button"
                        variant="ghost"
                        data-testid="explainer-cancel-generate"
                        className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3 text-xs"
                        onClick={handleCancelGenerate}
                      >
                        取消生成
                      </Button>
                    )}
                  </>
                )}
                {modelPending && (
                  <span role="status" data-testid="explainer-model-loading" className="text-xs text-[var(--secondary)]">
                    正在读取模型状态…
                  </span>
                )}
                {modelBlocked ? (
                  noMaterial ? (
                    onOpenNote ? (
                      <Button
                        type="button"
                        variant="primary"
                        className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                        onClick={onOpenNote}
                      >
                        <Icon icon={StickyNote} className="size-4" iconClassName="size-4" />
                        记下我的理解
                      </Button>
                    ) : null
                  ) : (
                    !sourceOpen && (
                      <Button
                        type="button"
                        variant="primary"
                        className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                        onClick={() => onSourceOpenChange(true)}
                      >
                        <Icon icon={BookOpen} className="size-4" iconClassName="size-4" />
                        查看原文对照
                      </Button>
                    )
                  )
                ) : noMaterial ? (
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                    onClick={() => {
                      setOpenSourceForBinding(true)
                      onSourceOpenChange(true)
                    }}
                  >
                    去绑定资料
                  </Button>
                ) : (
                  !sourceOpen && (
                    <Button
                      type="button"
                      variant="secondary"
                      className="h-9 min-h-0 shrink-0 whitespace-nowrap px-4 text-xs"
                      onClick={() => onSourceOpenChange(true)}
                    >
                      <Icon icon={BookOpen} className="size-4" iconClassName="size-4" />
                      查看原文对照
                    </Button>
                  )
                )}
              </div>
            </div>
          ) : (
            <ExplainerArticle
              key={currentModelId}
              title={doc.title}
              complexity={doc.complexity}
              html={doc.html}
              summaryMarkdown={doc.summaryMarkdown}
              fallbackBlocks={doc.fallbackBlocks}
              provenance={doc.provenance}
              degraded={mainDegradation.degraded}
              degradationReason={mainDegradation.reason}
              textAlternative={mainDegradation.textAlternative}
              visualization={doc.visualization ?? null}
              noMaterial={noMaterial}
              onCancelGenerate={handleCancelGenerate}
              elapsedSeconds={elapsedSeconds}
              iframeRef={mainIframeRef}
              onAppendToNote={onAppendToNote}
              onRegenerate={modelBlocked ? undefined : () => void handleGenerate({ regenerate: true })}
              generating={generating}
            />
          )}
        </section>

        {showingSelected && (
          <aside
            aria-label="已选图解"
            data-testid="explainer-secondary-pane"
            className="min-w-0 space-y-3 rounded-card border border-[var(--brand-border)] bg-[var(--panel-bg)] p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2">
              <h3 className="min-w-0 truncate text-xs font-semibold text-[var(--ink)]">
                {selectedRefTitle}
              </h3>
              <Button
                type="button"
                variant="secondary"
                className="h-8 min-h-0 shrink-0 px-3 text-xs"
                data-testid="explainer-back-to-current"
                onClick={() => setSelectedArtifactId(null)}
              >
                关闭图解
              </Button>
            </div>
            {selectedState === null || selectedState.status === 'loading' ? (
              <p role="status" className="py-6 text-sm text-[var(--secondary)]">
                正在读取这个图解…
              </p>
            ) : selectedState.status === 'openui' ? (
              <div className="space-y-2" data-testid="explainer-openui-anchor">
                <p className="text-xs leading-relaxed text-[var(--secondary)]">
                  这张交互图解来自教练，已在副栏打开；左侧本节讲解保持不变。
                </p>
                <div className="overflow-hidden rounded-card border border-[var(--border)] bg-[var(--panel-bg)]">
                  <ThreadOpenUICard
                    threadId={thread.id}
                    threadRevision={thread.revision}
                    onRefreshThread={onRefreshThread}
                    artifactId={selectedState.artifactId}
                  />
                </div>
              </div>
            ) : selectedState.status === 'failed' ? (
              <div
                role="alert"
                data-testid="explainer-model-failure"
                className="space-y-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
              >
                <p>{selectedState.message}</p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    className="h-8 min-h-0 px-3 text-xs"
                    onClick={() => {
                      setSelectedRead(null)
                      setSelectedReloadSeq((seq) => seq + 1)
                    }}
                  >
                    重试读取
                  </Button>
                </div>
              </div>
            ) : (
              <ExplainerArticle
                key={selectedState.artifact.artifactId}
                title={selectedState.artifact.title}
                complexity={selectedState.artifact.complexity}
                html={selectedState.artifact.html}
                summaryMarkdown={selectedState.artifact.summaryMarkdown}
                fallbackBlocks={selectedState.artifact.fallbackBlocks}
                provenance={selectedState.artifact.provenance}
                degraded={selectedState.artifact.degraded}
                degradationReason={selectedState.artifact.degradationReason}
                textAlternative={selectedState.artifact.textAlternative}
                visualization={selectedState.artifact.visualization}
                noMaterial={false}
                iframeRef={selectedIframeRef}
                onAppendToNote={onAppendToNote}
              />
            )}
          </aside>
        )}
      </div>
      {!sourceOpen && (explainer || showingSelected) && (
        <div className="mx-auto flex w-full max-w-[68ch] justify-end pt-1">
          <Button
            type="button"
            variant="ghost"
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2 text-xs text-[var(--muted)] hover:text-[var(--ink)]"
            data-testid="explainer-open-in-workspace"
            onClick={() => {
              const primaryRef = explainer
                ? {
                    kind: 'explainer' as const,
                    id: explainer.artifact.artifactId,
                    ...(typeof explainer.artifact.revision === 'number'
                      ? { revision: explainer.artifact.revision }
                      : {}),
                  }
                : null
              if (primaryRef && explainer) {
                const baseTitle = doc?.title?.trim() || explainer.artifact.title?.trim() || ''
                reportTabTitle(
                  primaryRef,
                  baseTitle && baseTitle !== '讲解'
                    ? baseTitle
                    : `本节讲解 · v${explainer.artifact.revision}`,
                )
              }
              if (showingSelected && selectedArtifactId) {
                const knownRef = conversationRefs.find((ref) => ref.artifactId === selectedArtifactId)
                const secondaryRef =
                  selectedState?.status === 'openui'
                    ? { kind: 'openui' as const, id: selectedState.artifactId }
                    : selectedState?.status === 'ready'
                      ? {
                          kind: 'explainer' as const,
                          id: selectedState.artifact.artifactId,
                          revision: selectedState.artifact.revision,
                        }
                      : artifactContentRef(knownRef ?? { artifactId: selectedArtifactId })
                const secondaryLabel = selectedRefTitle.trim()
                if (secondaryLabel) {
                  reportTabTitle(
                    secondaryRef,
                    secondaryRef.kind === 'explainer' &&
                      (secondaryLabel === '讲解' || secondaryLabel === doc?.title?.trim())
                      ? `${secondaryLabel} · v${secondaryRef.revision ?? 1}`
                      : secondaryLabel,
                  )
                }
                if (primaryRef) {
                  openContentInSplit(primaryRef, secondaryRef)
                } else {
                  openContent(secondaryRef)
                }
              } else if (primaryRef) {
                openContent(primaryRef)
              }
              if (location.pathname !== WORKSPACE_PATH) navigate(WORKSPACE_PATH)
            }}
          >
            <Icon icon={ExternalLink} className="size-4" iconClassName="size-4" />
            {showingSelected ? '在工作区分屏打开' : '在工作区单独打开'}
          </Button>
        </div>
      )}
    </div>
  )
}
