/**
 * 阅读视图里的**资料内问答**区（一次一问，不新开路由、不做原文渲染器）。
 *
 * 位置与边界：
 * - 渲染在阅读视图的内容区（来源行之下、正文滚动容器之上）：问答与它引用的正文
 *   同屏，引用点回原文时不会把回答滚走；数据由 {@link askDocument} 唯一提供，
 *   组件不 `fetch`（不变量 3）；
 * - 只做「问 → 答 → 引用」这一段：不流式、不存会话、不多轮，问题不落库；
 * - `topK` 不给用户调（`ASK_TOP_K` 一处写死），界面上不出现实现参数。
 *
 * 失败语义（本切片的验收重点）：
 * - `503 MODEL_NOT_CONFIGURED` → 走 `lib/model-guidance.ts` 的既有引导（同一个
 *   `ModelGuidance` 组件），**不**说成「没检索到」，也不留空白；
 * - 空问题 → 就地拦下，不发请求；
 * - 网络/其它错误 → 可读原因 + 「重试」，并且**保留上一次的回答**，用一行
 *   「本次失败；下面是上一次提问的回答」把两件事分开（不清空：清空会把上一份
 *   真实结果伪装成从未存在）。
 *
 * 无路由宿主：工作区视图可以在 `RouterProvider` 之外挂载（`NextStepBar` /
 * `ReadingContextRow` 同一约束）。`ModelGuidance` 的「去设置」是 `<Link>`，在那里
 * 会抛错，所以先问 `useInRouterContext()`：有路由就用既有组件，没有就只保留
 * 同一份文案（文案所有者仍是 `lib/model-guidance.ts`，这里不写第二句）。
 */

import { useId, useState } from 'react'
import { useInRouterContext } from 'react-router-dom'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { Button } from '@/components/ui/button'
import { isModelNotConfiguredError } from '@/lib/api-errors'
import { askDocument, type AskCitation, type AskResponse } from '@/lib/clients/documents'
import { modelGuidance, type ModelUnavailableReason } from '@/lib/model-guidance'

export type ReadingQaPanelProps = {
  /** 问题与回答都属于这一份资料；切资料时由调用方换 `key` 重置本区块。 */
  documentId: string
  /** 定位到原文锚点：复用阅读视图既有的引用跳转（`readingModel.setChunkId`）。 */
  onLocate: (chunkId: string) => void
  /** 当前正文里真实存在锚点的 chunk；不在里面就只陈述页号，不给假跳转。 */
  locatableChunkIds: ReadonlySet<string>
}

type Failure =
  | { kind: 'model'; reason: ModelUnavailableReason }
  | { kind: 'error'; message: string }

const INPUT_CLASS =
  'min-w-0 flex-1 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] px-2 py-1.5 text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

const SMALL_BUTTON_CLASS = 'min-h-8 px-3 text-xs'

export function ReadingQaPanel({ documentId, onLocate, locatableChunkIds }: ReadingQaPanelProps) {
  const inputId = useId()
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const [emptyHint, setEmptyHint] = useState(false)
  /** 上一次**成功**的回答；失败时保留，由 {@link Failure} 单独说明本次没过。 */
  const [answer, setAnswer] = useState<AskResponse | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  /** 失败的那一问（重试用它，不拿用户正在编辑的输入去猜）。 */
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null)

  async function submit(text: string) {
    const trimmed = text.trim()
    if (!trimmed) {
      // 空问题就地拦下：后端会回 422，但没必要发这一趟。
      setEmptyHint(true)
      return
    }

    setEmptyHint(false)
    setAsking(true)
    setFailure(null)
    setFailedQuestion(null)

    try {
      const response = await askDocument(documentId, trimmed)
      setAnswer(response)
    } catch (error) {
      setFailure(
        isModelNotConfiguredError(error)
          ? { kind: 'model', reason: error.reason }
          : { kind: 'error', message: readableMessage(error) },
      )
      setFailedQuestion(trimmed)
    } finally {
      setAsking(false)
    }
  }

  return (
    <form
      data-testid="reading-qa"
      aria-busy={asking}
      onSubmit={(event) => {
        event.preventDefault()
        void submit(question)
      }}
      className="shrink-0 border-b border-[var(--border)] px-3 py-2"
    >
      <div className="flex items-center gap-2">
        <label htmlFor={inputId} className="shrink-0 text-xs font-medium text-[var(--ink)]">
          问这份资料
        </label>
        <input
          id={inputId}
          type="text"
          autoComplete="off"
          value={question}
          placeholder="针对这份资料提一个问题"
          onChange={(event) => {
            setQuestion(event.target.value)
            if (emptyHint) setEmptyHint(false)
          }}
          className={INPUT_CLASS}
        />
        <Button type="submit" variant="secondary" disabled={asking} className={SMALL_BUTTON_CLASS}>
          {asking ? '提问中…' : '提问'}
        </Button>
      </div>

      {emptyHint ? (
        <p role="alert" className="mt-1 text-xs text-[var(--secondary)]">
          问题不能为空。
        </p>
      ) : null}

      <div data-testid="reading-qa-result" aria-live="polite" className="mt-2 space-y-2">
        {asking && !answer ? (
          <p className="text-xs text-[var(--secondary)]">正在检索资料并生成回答…</p>
        ) : null}

        {failure?.kind === 'model' ? (
          <div
            data-testid="reading-qa-model-missing"
            className="rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-2"
          >
            <MissingModelGuide reason={failure.reason} />
          </div>
        ) : null}

        {failure?.kind === 'error' ? (
          <div
            data-testid="reading-qa-error"
            className="space-y-1 rounded-card border border-[var(--border)] p-2"
          >
            <p className="text-sm font-medium text-[var(--ink)]">本次提问失败</p>
            <p className="text-sm leading-6 text-[var(--secondary)]">{failure.message}</p>
            <Button
              type="button"
              variant="secondary"
              className={SMALL_BUTTON_CLASS}
              onClick={() => void submit(failedQuestion ?? question)}
            >
              重试
            </Button>
          </div>
        ) : null}

        {answer ? (
          <div
            data-testid="reading-qa-answer"
            aria-busy={asking}
            className="max-h-64 space-y-2 overflow-auto rounded-card border border-[var(--border)] bg-[var(--surface-soft)] p-2"
          >
            {failure ? (
              <p data-testid="reading-qa-stale" className="text-xs text-[var(--secondary)]">
                本次失败；下面是上一次提问的回答。
              </p>
            ) : null}
            <p className="text-xs text-[var(--secondary)]">问：{answer.question}</p>
            <p className="whitespace-pre-wrap break-words text-sm leading-6 text-[var(--ink)]">
              {answer.answer}
            </p>
            {answer.citations.length > 0 ? (
              <CitationList
                citations={answer.citations}
                locatableChunkIds={locatableChunkIds}
                onLocate={onLocate}
              />
            ) : null}
          </div>
        ) : null}
      </div>
    </form>
  )
}

/**
 * 引用列表：页号 + 原文片段，一条都不省略。
 *
 * 能点的那一条走阅读视图既有的引用跳转（同一个 `chunkId` 锚点）；当前正文里没有
 * 这个锚点时只写页号——不给一个点了没反应的动作（`P-19`）。
 */
function CitationList({
  citations,
  locatableChunkIds,
  onLocate,
}: {
  citations: AskCitation[]
  locatableChunkIds: ReadonlySet<string>
  onLocate: (chunkId: string) => void
}) {
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium text-[var(--secondary)]">来源引用（{citations.length}）</p>
      <ul aria-label="来源引用" className="space-y-1">
        {citations.map((citation) => (
          <li
            key={citation.chunkId}
            data-testid="reading-qa-citation"
            className="border-l-2 border-[var(--border)] pl-2"
          >
            {locatableChunkIds.has(citation.chunkId) ? (
              <button
                type="button"
                onClick={() => onLocate(citation.chunkId)}
                title="定位到原文这一段"
                className="rounded px-1 text-xs text-[var(--primary)] underline decoration-[var(--border)] underline-offset-2 hover:decoration-[var(--primary)]"
              >
                第 {citation.pageNumber} 页
              </button>
            ) : (
              <span
                title="这段引用不在当前正文里，无法定位"
                className="px-1 text-xs text-[var(--secondary)]"
              >
                第 {citation.pageNumber} 页
              </span>
            )}
            <p className="text-xs leading-5 text-[var(--secondary)]">{citation.quote}</p>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** 有路由就复用既有引导组件；没有就只渲染同一份文案（不编第二句，也不给会抛错的链接）。 */
function MissingModelGuide({ reason }: { reason: unknown }) {
  const inRouter = useInRouterContext()
  if (inRouter) return <ModelGuidance reason={reason} />
  const guidance = modelGuidance(reason)
  return (
    <div data-testid="model-guidance" data-model-reason={guidance.reason} className="space-y-1">
      <p className="font-semibold text-[var(--ink)]">{guidance.title}</p>
      <p className="text-sm leading-6 text-muted-foreground">{guidance.detail}</p>
    </div>
  )
}

function readableMessage(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '提问失败，请稍后重试'
}
