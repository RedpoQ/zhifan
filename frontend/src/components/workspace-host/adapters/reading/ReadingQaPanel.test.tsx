/**
 * 阅读视图里的资料问答区。
 *
 * 这组用例锁定四件事：一次一问（挂载不自动提问）、引用可见且能点回原文锚点、
 * 三种失败语义各一条（没模型 / 空问题 / 网络失败且保留上一次回答）、以及可读的
 * 无障碍结构（label、aria-busy、aria-live、列表）。
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ModelNotConfiguredError } from '@/lib/api-errors'
import { askDocument, type AskResponse } from '@/lib/clients/documents'
import { ReadingQaPanel } from './ReadingQaPanel'

vi.mock('@/lib/clients/documents', () => ({ askDocument: vi.fn() }))

const ANSWER: AskResponse = {
  documentId: 'doc_1',
  question: '第一段讲了什么',
  answer: '第一段讲了训练流程。',
  citations: [
    { pageNumber: 3, chunkId: 'chunk_1', quote: '第一段正文原文' },
    { pageNumber: 7, chunkId: 'chunk_x', quote: '别处的一段原文' },
  ],
  status: 'answered',
  errorMessage: null,
}

/** 当前正文里真实存在锚点的 chunk（`chunk_x` 不在，用来锁「不给假跳转」）。 */
const LOCATABLE = new Set(['chunk_1'])

function renderPanel(onLocate = vi.fn()) {
  render(
    <MemoryRouter>
      <ReadingQaPanel documentId="doc_1" onLocate={onLocate} locatableChunkIds={LOCATABLE} />
    </MemoryRouter>,
  )
  return { onLocate }
}

function ask(question: string) {
  fireEvent.change(screen.getByLabelText('问这份资料'), { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: '提问' }))
}

function deferred<T>() {
  let resolve: ((value: T) => void) | undefined
  let reject: ((reason: unknown) => void) | undefined
  const promise = new Promise<T>((resolveFn, rejectFn) => {
    resolve = resolveFn
    reject = rejectFn
  })
  return { promise, resolve: resolve!, reject: reject! }
}

beforeEach(() => {
  vi.mocked(askDocument).mockReset()
})

describe('资料问答：一次一问', () => {
  it('挂载时不自动提问，显式提交后才请求一次', async () => {
    vi.mocked(askDocument).mockResolvedValue(ANSWER)
    renderPanel()

    // 挂载后没有任何请求：问答只在用户动作之后发生。
    expect(askDocument).not.toHaveBeenCalled()

    ask('第一段讲了什么')

    expect(await screen.findByText('第一段讲了训练流程。')).toBeInTheDocument()
    expect(askDocument).toHaveBeenCalledTimes(1)
    expect(askDocument).toHaveBeenCalledWith('doc_1', '第一段讲了什么')
  })

  it('回答正文与来源引用可见：列表结构，逐条有页号与原文片段', async () => {
    vi.mocked(askDocument).mockResolvedValue(ANSWER)
    renderPanel()

    ask('第一段讲了什么')
    const answer = await screen.findByTestId('reading-qa-answer')

    expect(answer).toHaveTextContent(ANSWER.answer)

    const list = within(answer).getByRole('list', { name: '来源引用' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(ANSWER.citations.length)
    expect(items[0]).toHaveTextContent('第 3 页')
    expect(items[0]).toHaveTextContent('第一段正文原文')
    expect(items[1]).toHaveTextContent('第 7 页')
    expect(items[1]).toHaveTextContent('别处的一段原文')

    // 正文里没有这个锚点的引用只陈述页号：不给点了没反应的动作。
    expect(within(items[1]).queryByRole('button')).toBeNull()
  })

  it('点引用复用阅读视图既有的跳转：把 chunkId 交给 onLocate', async () => {
    vi.mocked(askDocument).mockResolvedValue(ANSWER)
    const { onLocate } = renderPanel()

    ask('第一段讲了什么')
    const list = await screen.findByRole('list', { name: '来源引用' })
    fireEvent.click(within(list).getByRole('button', { name: '第 3 页' }))

    expect(onLocate).toHaveBeenCalledWith('chunk_1')
  })
})

describe('失败语义', () => {
  it('没有可用模型时显示既有引导，而不是「没检索到」或空态', async () => {
    vi.mocked(askDocument).mockRejectedValue(new ModelNotConfiguredError('no_profile'))
    renderPanel()

    ask('第一段讲了什么')

    const guidance = await screen.findByTestId('model-guidance')
    expect(guidance).toHaveAttribute('data-model-reason', 'no_profile')
    // 复用既有文案与入口（`lib/model-guidance.ts` + `ModelGuidance`）。
    expect(guidance).toHaveTextContent('还没有可用的模型')
    expect(screen.getByRole('link', { name: '去设置配置模型' })).toBeInTheDocument()

    // 不许把「没配模型」伪装成检索结果。
    expect(screen.queryByText(/没有检索到/)).toBeNull()
    expect(screen.getByTestId('reading-qa-result')).not.toBeEmptyDOMElement()
  })

  it('空问题就地提示，不发请求', async () => {
    renderPanel()

    fireEvent.click(screen.getByRole('button', { name: '提问' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('问题不能为空。')
    expect(askDocument).not.toHaveBeenCalled()
  })

  it('网络失败给出可读原因与重试，并保留上一次的回答', async () => {
    vi.mocked(askDocument)
      .mockResolvedValueOnce(ANSWER)
      .mockRejectedValueOnce(new Error('无法连接本地后端服务，请确认 http://127.0.0.1:8010 已启动。'))
      .mockResolvedValueOnce(ANSWER)

    renderPanel()

    ask('第一段讲了什么')
    expect(await screen.findByText('第一段讲了训练流程。')).toBeInTheDocument()

    ask('第二段讲了什么')

    const error = await screen.findByTestId('reading-qa-error')
    expect(error).toHaveTextContent('无法连接本地后端服务')
    // 明确选定的语义：保留上一次回答，并标明这次失败。
    expect(screen.getByTestId('reading-qa-answer')).toHaveTextContent('第一段讲了训练流程。')
    expect(screen.getByTestId('reading-qa-stale')).toHaveTextContent('本次失败')

    fireEvent.click(within(error).getByRole('button', { name: '重试' }))

    await waitFor(() => expect(askDocument).toHaveBeenCalledTimes(3))
    // 重试的是失败的那一问，不是用户此刻正在编辑的输入。
    expect(vi.mocked(askDocument).mock.calls[2]).toEqual(['doc_1', '第二段讲了什么'])
    await waitFor(() => expect(screen.queryByTestId('reading-qa-error')).toBeNull())
  })
})

describe('无障碍结构', () => {
  it('输入有可读 label，结果区是 aria-live，提交中 aria-busy', async () => {
    const pending = deferred<AskResponse>()
    vi.mocked(askDocument).mockImplementation(() => pending.promise)
    renderPanel()

    expect(screen.getByLabelText('问这份资料')).toBeInTheDocument()
    expect(screen.getByTestId('reading-qa-result')).toHaveAttribute('aria-live', 'polite')

    ask('第一段讲了什么')

    await waitFor(() =>
      expect(screen.getByTestId('reading-qa')).toHaveAttribute('aria-busy', 'true'),
    )
    expect(screen.getByRole('button', { name: '提问中…' })).toBeDisabled()

    pending.resolve(ANSWER)

    await waitFor(() =>
      expect(screen.getByTestId('reading-qa')).toHaveAttribute('aria-busy', 'false'),
    )
    expect(screen.getByTestId('reading-qa-answer')).toHaveTextContent(ANSWER.answer)
  })
})
