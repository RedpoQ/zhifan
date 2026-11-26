import { useCallback, useEffect, useRef, useState } from 'react'
import { BookOpen, ExternalLink, RefreshCw, Sparkles, StickyNote } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'

import { ThreadSourcePane } from '@/components/study-thread/ThreadSourcePane'
import { Button } from '@/components/ui/button'
import {
  generateUnitExplanation,
  getUnitExplanation,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'
import { WORKSPACE_PATH } from '@/lib/routes'
import { openContent } from '@/lib/workspace/open-content'
import type {
  SourceState,
  StudyThread,
  StudyThreadSourceRef,
} from '@/lib/clients/study-threads'

interface ThreadExplainPaneProps {
  thread: StudyThread
  sourceState: SourceState
  onBindSource: (sourceRef: StudyThreadSourceRef | null) => Promise<void>
  onAppendToNote: (text: string) => void
  onExplainExcerpt?: (payload: {
    excerpt: string
    sourceTitle: string
  }) => void
}

export function ThreadExplainPane({
  thread,
  sourceState,
  onBindSource,
  onAppendToNote,
  onExplainExcerpt,
}: ThreadExplainPaneProps) {
  const iframeRef = useRef<HTMLIFrameElement | null>(null)
  const navigate = useNavigate()
  const location = useLocation()
  const [showSource, setShowSource] = useState(false)
  const [openSourceForBinding, setOpenSourceForBinding] = useState(false)
  // 讲解**不依赖**资料：没有绑定学习单元时走后端「无资料模式」（一般知识讲解，
  // 返回里带 materialScope: 'none'）。资料是可选增强，不是前置条件
  // （PRODUCT_DEFINITION DEF-03 / PRD P0-01）。
  const hasMaterial = sourceState.status !== 'none'
  const [explainer, setExplainer] = useState<UnitExplainerResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadCached = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    setError(null)
    try {
      const res = await getUnitExplanation({ studyThreadId: thread.id }, signal)
      setExplainer(res)
    } catch {
      // 404 or uncached: keep null without error banner
      setExplainer(null)
    } finally {
      setLoading(false)
    }
  }, [thread.id])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void loadCached(controller.signal)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [loadCached])

  useEffect(() => {
    function handleMessage(event: MessageEvent) {
      const data = event.data as { type?: string; summary?: string } | null
      if (!data || data.type !== 'zhifan:explainer:snapshot') return
      if (typeof data.summary === 'string' && data.summary.trim()) {
        onAppendToNote(data.summary.trim())
      }
    }
    window.addEventListener('message', handleMessage)
    return () => window.removeEventListener('message', handleMessage)
  }, [onAppendToNote])

  async function handleGenerate(options: { forceInteractive?: boolean; regenerate?: boolean } = {}) {
    if (generating) return
    setGenerating(true)
    setError(null)
    try {
      const res = await generateUnitExplanation({
        studyThreadId: thread.id,
        forceInteractive: options.forceInteractive,
        regenerate: options.regenerate,
      })
      setExplainer(res)
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : '生成讲解失败，请稍后重试')
    } finally {
      setGenerating(false)
    }
  }

  function handleSnapshotToNote() {
    const doc = explainer?.artifact.document
    if (!doc) return
    try {
      iframeRef.current?.contentWindow?.postMessage(
        { type: 'zhifan:explainer:request-snapshot' },
        '*',
      )
    } catch {
      // ignore postMessage failure in restricted environments
    }
    onAppendToNote(`【演示要点 · ${doc.title}】\n${doc.summaryMarkdown.slice(0, 200)}`)
  }

  async function handleSourceBound(nextRef: StudyThreadSourceRef | null) {
    await onBindSource(nextRef)
    if (openSourceForBinding && nextRef) {
      setOpenSourceForBinding(false)
      setShowSource(false)
    }
  }

  const doc = explainer?.artifact.document
  const isInteractive = Boolean(doc && doc.complexity === 'interactive' && doc.html.trim())
  // 已生成的讲解以返回的标记为准（用户刚绑上资料时，缓存里仍是旧的无资料讲解）；
  // 还没生成时，用线程当前是否绑定资料判断。
  const noMaterial = doc ? doc.materialScope === 'none' : !hasMaterial

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-soft)] pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant={showSource ? 'secondary' : 'ghost'}
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
            onClick={() => {
              if (showSource) {
                setShowSource(false)
                setOpenSourceForBinding(false)
              } else {
                setShowSource(true)
              }
            }}
          >
            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
            {showSource ? '返回讲解' : '看原文'}
          </Button>
          {!showSource && doc && !isInteractive && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
              disabled={generating}
              onClick={() => void handleGenerate({ forceInteractive: true })}
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              转为可交互演示
            </Button>
          )}
          {!showSource && doc && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
              disabled={generating}
              onClick={() => void handleGenerate({ regenerate: true })}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              重新生成
            </Button>
          )}
          {/*
            讲解是一个**独立内容**：在工作区作为自己的标签打开（可并排看两个版本、
            可单独关掉），而不是只能活在线程的这个窗格里。重新生成会得到新版本，
            旧版本标签不被覆盖，所以这里把版本也带上。
          */}
          {!showSource && explainer && (
            <Button
              type="button"
              variant="ghost"
              className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
              data-testid="explainer-open-in-workspace"
              onClick={() => {
                const artifact = explainer.artifact
                openContent({
                  kind: 'explainer',
                  id: artifact.artifactId,
                  ...(typeof artifact.revision === 'number'
                    ? { revision: artifact.revision }
                    : {}),
                })
                if (location.pathname !== WORKSPACE_PATH) navigate(WORKSPACE_PATH)
              }}
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              在工作区单独打开
            </Button>
          )}
        </div>
        {!showSource && isInteractive && (
          <Button
            type="button"
            variant="secondary"
            className="h-8 min-h-0 shrink-0 whitespace-nowrap px-2.5 text-xs"
            onClick={handleSnapshotToNote}
          >
            <StickyNote className="h-3.5 w-3.5" aria-hidden="true" />
            演示状态记入笔记
          </Button>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-control border border-[var(--error-border)] bg-[var(--error-bg)] px-3 py-2 text-xs text-[var(--error-text)]"
        >
          {error}
        </div>
      )}

      {showSource ? (
        <ThreadSourcePane
          sourceState={sourceState}
          defaultEditingSource={openSourceForBinding}
          onBindSource={handleSourceBound}
          onQuoteEvidence={({ evidenceQuote }) => {
            onAppendToNote(`> 原文摘录：${evidenceQuote}`)
          }}
          onExplainExcerpt={(payload) => {
            onExplainExcerpt?.(payload)
          }}
        />
      ) : loading ? (
        <p className="py-6 text-sm text-[var(--secondary)]">正在读取本节讲解…</p>
      ) : !doc ? (
        <div className="space-y-3 rounded-card border border-[var(--border)] bg-[var(--surface)] p-5">
          <p className="text-sm font-medium text-[var(--ink)]">
            {thread.title || thread.problemStatement}
          </p>
          <p className="text-sm leading-relaxed text-[var(--secondary)]">
            {noMaterial ? (
              <span data-testid="explainer-no-material">
                当前没有绑定资料，讲解会使用一般知识（可以举例、出练习），不是来自你的资料；
                绑定资料后可以对照原文。
              </span>
            ) : (
              '点击下方按钮，按当前章节生成结构化精讲（必要时自动附带可交互演示）。'
            )}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="primary"
              className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3.5 text-xs"
              disabled={generating}
              onClick={() => void handleGenerate()}
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              {generating ? '正在生成讲解…' : '生成本节讲解'}
            </Button>
            {noMaterial && (
              <Button
                type="button"
                variant="secondary"
                className="h-9 min-h-0 shrink-0 whitespace-nowrap px-3.5 text-xs"
                onClick={() => {
                  setOpenSourceForBinding(true)
                  setShowSource(true)
                }}
              >
                去绑定资料
              </Button>
            )}
          </div>
          {noMaterial && (
            <p className="text-xs leading-relaxed text-[var(--secondary)]">
              资料是可选增强，不是前置条件：没有资料也能生成讲解。
            </p>
          )}
        </div>
      ) : (
        <article className="space-y-4">
          {isInteractive && (
            <iframe
              ref={iframeRef}
              title={doc.title}
              sandbox="allow-scripts"
              srcDoc={doc.html}
              className="min-h-80 w-full rounded-card border border-[var(--border)] bg-[var(--panel-bg)]"
            />
          )}

          <div className="group relative rounded-card px-1 py-1 hover:bg-[var(--surface)]">
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-base font-semibold text-[var(--ink)]">{doc.title}</h3>
              <button
                type="button"
                onClick={() => onAppendToNote(`【${doc.title}】\n${doc.summaryMarkdown}`)}
                className="inline-flex min-h-11 shrink-0 items-center whitespace-nowrap rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] sm:min-h-8"
              >
                记入笔记
              </button>
            </div>
            {noMaterial && (
              <p
                className="mt-2 rounded-control border border-[var(--border-soft)] bg-[var(--surface)] px-2.5 py-1.5 text-xs leading-relaxed text-[var(--secondary)]"
                data-testid="explainer-no-material"
              >
                这条线程没有绑定资料：本次讲解使用一般知识，不是来自你的资料。
              </p>
            )}
            <div className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink)]">
              {doc.summaryMarkdown}
            </div>
          </div>

          {doc.fallbackBlocks.length > 0 && (
            <div className="space-y-2 border-t border-[var(--border-soft)] pt-3">
              {doc.fallbackBlocks.map((block, index) => (
                <div
                  key={`${block.kind}-${index}`}
                  className="group flex items-start justify-between gap-3 rounded-control px-2 py-1.5 hover:bg-[var(--surface)]"
                >
                  <p className="text-sm leading-relaxed text-[var(--on-surface-variant)]">
                    {block.text}
                  </p>
                  <button
                    type="button"
                    onClick={() => onAppendToNote(block.text)}
                    className="inline-flex min-h-11 shrink-0 items-center whitespace-nowrap rounded-control border border-[var(--field-border)] bg-[var(--panel-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--secondary)] transition-colors hover:bg-[var(--state-hover)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)] sm:min-h-8"
                  >
                    记入笔记
                  </button>
                </div>
              ))}
            </div>
          )}
        </article>
      )}
    </div>
  )
}
