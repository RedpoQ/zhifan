/**
 * `explainer` 内容类型的中央工作区视图。
 *
 * 与 OpenUI 卡的区别（也是它需要独立 kind 的原因）：讲解是**只读的教学内容**
 * （后端 `interactive_html` artifact），没有组件树、没有作答提交、没有本地的
 * 交互状态；它要做的事只有一件——在中央工作区像一个标签那样被打开、并排比较
 * 两个版本、然后关掉。
 *
 * 边界：
 * - 读取只走既有 client `GET /api/artifacts/{id}`（`lib/clients/artifacts`），
 *   不 `fetch`、不 `invoke`；解码归 `decodeExplainerArtifact`，这里不重复判定；
 * - HTML 只在 `sandbox="allow-scripts"` 的 iframe 里运行（没有
 *   `allow-same-origin`，模型产出的脚本拿不到应用上下文），与学习线程里的
 *   `ThreadExplainPane` 用同一策略；
 * - 只显示服务端事实（标题、版本、来源），不推断掌握度、不生成 Evidence；
 * - 加载态是**推导**出来的，不是在 effect 里同步 setState：读到的结果带自己的
 *   key（artifactId@请求版本），key 不匹配就是「还在读」。切换标签/版本时不会
 *   先闪一帧上一份内容，也不触发 `react-hooks/set-state-in-effect`。
 */

import { useEffect, useRef, useState } from 'react'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { MarkdownText } from '@/components/ui/markdown-text'
import type { TabRendererProps } from '@/components/workspace-host/registry'
import { generateUnitExplanation, getArtifact } from '@/lib/clients/artifacts'
import {
  describePaneContentFailure,
  paneContentStore,
  type PaneContentFailure,
} from '@/lib/study-thread/pane-content-state'
import {
  decodeExplainerArtifact,
  isDeterministicFallback,
  LEGACY_FALLBACK_NOTICE,
  type ExplainerArtifact,
} from '@/lib/workspace/explainer-artifact'
import {
  ExplainerDegradedNotice,
  ExplainerSummaryDegradedHint,
} from './ExplainerDegradedNotice'
import { ExplainerSandboxFrame } from './ExplainerSandboxFrame'

type Loaded =
  | { status: 'ready'; artifact: ExplainerArtifact; servedRevisionMismatch: boolean }
  | { status: 'failed'; message: string }

function describeFailure(reason: unknown): string {
  if (reason instanceof Error && reason.message) return reason.message
  return '读取这次讲解失败，请稍后重试'
}

export function ExplainerView({ content, reportTitle }: TabRendererProps) {
  const ref = content.kind === 'explainer' ? content : null
  const artifactId = ref?.id ?? ''
  const requestedRevision = ref?.revision
  /** 结果连同它的请求键：键不同 = 还没读到这一份。 */
  const [loaded, setLoaded] = useState<{ key: string; result: Loaded } | null>(null)
  const [regeneratingKey, setRegeneratingKey] = useState<string | null>(null)
  const [regenerateFailure, setRegenerateFailure] = useState<{
    key: string
    failure: PaneContentFailure
  } | null>(null)
  const activeKeyRef = useRef('')
  const mountedRef = useRef(true)
  const key = `${artifactId}@${requestedRevision ?? ''}`

  useEffect(() => {
    activeKeyRef.current = key
  }, [key])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (!artifactId) return
    const controller = new AbortController()
    let cancelled = false
    getArtifact(artifactId, controller.signal, requestedRevision)
      .then((raw) => {
        if (cancelled || controller.signal.aborted) return
        const decoded = decodeExplainerArtifact(raw)
        if (!decoded.ok) {
          reportTitle?.(null)
          setLoaded({ key, result: { status: 'failed', message: decoded.detail } })
          return
        }
        const titleText = decoded.artifact.title.trim()
        reportTitle?.(
          titleText && titleText !== '讲解'
            ? titleText
            : `讲解 · v${decoded.artifact.revision}`,
        )
        setLoaded({
          key,
          result: {
            status: 'ready',
            artifact: decoded.artifact,
            // Older backends may ignore the requested revision.
            servedRevisionMismatch:
              requestedRevision !== undefined && requestedRevision !== decoded.artifact.revision,
          },
        })
      })
      .catch((reason: unknown) => {
        if (cancelled || controller.signal.aborted) return
        reportTitle?.(null)
        setLoaded({ key, result: { status: 'failed', message: describeFailure(reason) } })
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [artifactId, key, requestedRevision, reportTitle])

  if (!artifactId) {
    return (
      <div
        role="alert"
        data-testid="explainer-view-error"
        className="m-3 rounded-2xl border border-dashed border-[var(--border)] bg-[var(--panel-bg)] px-5 py-6 text-left"
      >
        <p className="text-sm font-semibold text-[var(--ink)]">这次讲解打不开</p>
        <p className="mt-2 text-sm leading-6 text-[var(--secondary)]">这个标签没有对应的讲解。</p>
      </div>
    )
  }

  const state = loaded && loaded.key === key ? loaded.result : null

  if (!state) {
    return (
      <div className="p-5 text-sm text-[var(--secondary)]" data-testid="explainer-view-loading">
        正在读取这次讲解…
      </div>
    )
  }

  if (state.status === 'failed') {
    return (
      <div
        role="alert"
        data-testid="explainer-view-error"
        className="m-3 rounded-2xl border border-dashed border-[var(--border)] bg-[var(--panel-bg)] px-5 py-6 text-left"
      >
        <p className="text-sm font-semibold text-[var(--ink)]">这次讲解打不开</p>
        <p className="mt-2 text-sm leading-6 text-[var(--secondary)]">{state.message}</p>
        <p className="mt-2 text-xs leading-5 text-[var(--secondary)]">
          标签与其它内容不受影响；可以从学习线程里重新生成或打开别的讲解。
        </p>
      </div>
    )
  }

  const { artifact, servedRevisionMismatch } = state

  const isInteractive = artifact.complexity === 'interactive' && Boolean(artifact.html.trim())
  const isRegenerating = regeneratingKey === key
  const activeRegenerateFailure =
    regenerateFailure && regenerateFailure.key === key ? regenerateFailure.failure : null

  async function handleRegenerate() {
    const target = artifact.regenerateTarget
    if (!target || isRegenerating) return
    const keyAtStart = key
    setRegeneratingKey(keyAtStart)
    setRegenerateFailure(null)
    if ('studyThreadId' in target) {
      paneContentStore.beginExplainerGeneration(target.studyThreadId)
    }
    try {
      const res = await generateUnitExplanation({ ...target, regenerate: true })
      if ('studyThreadId' in target) {
        paneContentStore.resolveExplainerGeneration(target.studyThreadId, res)
      }
      if (!mountedRef.current || activeKeyRef.current !== keyAtStart) return
      const normalizedRaw = {
        ...res.artifact,
        kind:
          res.artifact.rendererKind === 'interactive_html'
            ? 'interactive_html'
            : res.artifact.kind,
      }
      const decoded = decodeExplainerArtifact(normalizedRaw)
      if (!decoded.ok) {
        setRegenerateFailure({
          key: keyAtStart,
          failure: { kind: 'message', message: decoded.detail, retry: 'regenerate' },
        })
        return
      }
      const nextArtifact: ExplainerArtifact = {
        ...decoded.artifact,
        regenerateTarget: decoded.artifact.regenerateTarget ?? target,
      }
      reportTitle?.(nextArtifact.title)
      setLoaded({
        key: keyAtStart,
        result: { status: 'ready', artifact: nextArtifact, servedRevisionMismatch: false },
      })
    } catch (reason: unknown) {
      if ('studyThreadId' in target) {
        paneContentStore.failExplainer(target.studyThreadId, reason, 'regenerate')
      }
      if (!mountedRef.current || activeKeyRef.current !== keyAtStart) return
      setRegenerateFailure({
        key: keyAtStart,
        failure: describePaneContentFailure(reason, {
          fallback: '重新生成讲解失败，已有内容已保留，可重试。',
          retry: 'regenerate',
        }),
      })
    } finally {
      if (mountedRef.current) {
        setRegeneratingKey((current) => (current === keyAtStart ? null : current))
      }
    }
  }

  return (
    <div
      data-testid="explainer-view"
      data-artifact-id={artifact.artifactId}
      data-revision={artifact.revision}
      data-complexity={artifact.complexity}
      data-visualization-needed={
        artifact.visualization ? String(artifact.visualization.needed) : undefined
      }
      data-visualization-genre={artifact.visualization?.genre}
      data-visualization-medium={artifact.visualization?.medium}
      className="h-full min-h-0 overflow-y-auto bg-[var(--panel-bg)] px-4 py-4 sm:px-5 sm:py-5"
    >
      <div
        className={`mx-auto w-full min-w-0 space-y-3 ${
          isInteractive ? 'max-w-[56rem]' : 'max-w-[68ch]'
        }`}
      >
        <header className="space-y-2 border-b border-[var(--border-soft)] pb-3">
          <div className="space-y-1">
            <h2 className="text-base font-semibold text-[var(--ink)]">{artifact.title}</h2>
            <p className="text-xs text-[var(--secondary)]" data-testid="explainer-view-meta">
              讲解 · 版本 {artifact.revision}
              {isInteractive ? ' · 可交互演示' : ' · 静态讲解'}
            </p>
          </div>
          {/* 来源是服务端事实：只标认得出的旧版占位，不推断、不标“AI 生成”。 */}
          {isDeterministicFallback(artifact.provenance) ? (
            <p
              role="status"
              data-testid="explainer-view-provenance"
              className="text-xs leading-5 text-[var(--secondary)]"
            >
              {LEGACY_FALLBACK_NOTICE}
            </p>
          ) : null}
          {servedRevisionMismatch ? (
            <p
              role="status"
              data-testid="explainer-view-revision-notice"
              className="text-xs leading-5 text-[var(--secondary)]"
            >
              这次讲解服务端已经更新到版本 {artifact.revision}；这个标签打开时是版本{' '}
              {requestedRevision}。下面是服务端当前的版本；想并排比较可以再打开一次。
            </p>
          ) : null}
          {isRegenerating ? (
            <p
              role="status"
              aria-live="polite"
              data-testid="explainer-view-regenerating"
              className="border-l-2 border-[var(--primary)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
            >
              正在重新生成讲解，当前内容保留到新版本返回。
            </p>
          ) : null}
          {activeRegenerateFailure ? (
            <div
              role="alert"
              data-testid="explainer-view-regenerate-error"
              data-failure-kind={activeRegenerateFailure.kind}
              className="space-y-2 border-l-2 border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
            >
              {activeRegenerateFailure.kind === 'model' ? (
                <ModelGuidance reason={activeRegenerateFailure.reason} forExplanation />
              ) : (
                <p>{activeRegenerateFailure.message}</p>
              )}
            </div>
          ) : null}
          <ExplainerDegradedNotice
            reason={artifact.demoFallbackReason}
            testId="explainer-view-degraded"
            onRegenerate={artifact.regenerateTarget ? () => void handleRegenerate() : undefined}
            regenerating={isRegenerating}
          />
        </header>

        {isInteractive ? (
          <ExplainerSandboxFrame
            title={artifact.title}
            html={artifact.html}
            testId="explainer-view-frame"
          />
        ) : null}

        {artifact.summaryMarkdown ? (
          <div data-testid="explainer-view-summary" className="mx-auto w-full max-w-[68ch]">
            <ExplainerSummaryDegradedHint
              reason={artifact.demoFallbackReason}
              testId="explainer-view-summary-degraded-hint"
            />
            <MarkdownText
              className="mt-2 space-y-2 break-words text-sm leading-relaxed text-[var(--ink)]"
              text={artifact.summaryMarkdown}
            />
          </div>
        ) : null}

        {artifact.fallbackBlocks.length > 0 ? (
          <ul
            data-testid="explainer-view-blocks"
            className="mx-auto w-full max-w-[68ch] space-y-1.5 text-sm leading-relaxed text-[var(--ink)]"
          >
            {artifact.fallbackBlocks.map((block, index) => (
              <li key={`${block.kind}#${index}`}>
                <MarkdownText
                  className="space-y-1 break-words text-sm leading-relaxed text-[var(--ink)]"
                  text={block.text}
                />
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  )
}
