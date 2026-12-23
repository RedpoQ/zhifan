import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadExplainPane } from '@/components/study-thread/ThreadExplainPane'
import {
  EXPLAINER_FRAME_DEFAULT_HEIGHT,
  EXPLAINER_FRAME_MAX_HEIGHT,
  EXPLAINER_SNAPSHOT_REQUEST_TYPE,
  EXPLAINER_SNAPSHOT_TIMEOUT_MS,
} from '@/components/workspace-host/explainer-frame-protocol'
import {
  ArtifactApiError,
  getArtifact,
  getUnitExplanation,
  type UnitExplainerResponse,
} from '@/lib/clients/artifacts'
import {
  cancelExplainerGeneration,
  ExplainerGenerationUnproductive,
  resumeExplainerGeneration,
  runExplainerGeneration,
} from '@/lib/study-thread/explainer-generation'
import { listConversationArtifacts } from '@/lib/clients/agent'
import type { StudyThread, StudyThreadBundle } from '@/lib/clients/study-threads'
import {
  MODEL_GUIDANCE_SETTINGS_TAB,
  type ModelUnavailableReason,
} from '@/lib/model-guidance'
import { paneContentStore } from '@/lib/study-thread/pane-content-state'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'
import { useExplainerCache } from '@/lib/study-thread/use-explainer-cache'

// 中央的渲染器分派是本组件的职责；交互卡内部渲染（OpenUI 运行时）不在本文件范围。
vi.mock('@/components/study-thread/ThreadOpenUICard', () => ({
  ThreadOpenUICard: ({ artifactId }: { artifactId: string }) => (
    <div data-testid="thread-openui-card" data-artifact-id={artifactId} />
  ),
}))

vi.mock('@/lib/clients/artifacts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/artifacts')>()
  return {
    ...actual,
    getUnitExplanation: vi.fn(),
    getArtifact: vi.fn(),
  }
})

// 生成走的是会话编排（#1228）：面板不再直接调 `generateUnitExplanation`，
// 所以这里替的是编排层的接缝——它本来就是「一次生成」的单位。
vi.mock('@/lib/study-thread/explainer-generation', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('@/lib/study-thread/explainer-generation')>()
  return {
    ...actual,
    runExplainerGeneration: vi.fn(),
    cancelExplainerGeneration: vi.fn(),
    resumeExplainerGeneration: vi.fn(),
  }
})

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, listConversationArtifacts: vi.fn() }
})

const getExplanationMock = vi.mocked(getUnitExplanation)
const generateExplanationMock = vi.mocked(runExplainerGeneration)
const cancelSessionMock = vi.mocked(cancelExplainerGeneration)
const resumeGenerationMock = vi.mocked(resumeExplainerGeneration)
const getArtifactMock = vi.mocked(getArtifact)
const listArtifactsMock = vi.mocked(listConversationArtifacts)

const THREAD: StudyThread = {
  id: 'thread-explain-1',
  title: '相关性与因果',
  problemStatement: '说明相关性为什么不能直接推出因果',
  checkpointSummary: null,
  nextAction: null,
  revision: 1,
  sourceRef: null,
  noteId: 'note-1',
  conversationId: 'conv-1',
  reviewSessionId: null,
  objectiveVersionId: null,
  createdAt: '2026-11-28T00:00:00Z',
  updatedAt: '2026-11-28T00:00:00Z',
}

function explainerResponse(summary: string): UnitExplainerResponse {
  return {
    status: 'generated',
    complexity: 'static_card',
    provenance: 'test',
    materialScope: 'none',
    artifact: {
      artifactId: `artifact-${summary}`,
      kind: 'lesson',
      title: '本节精讲',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        materialScope: 'none',
        title: '本节精讲',
        summaryMarkdown: summary,
        html: '',
        fallbackBlocks: [],
        provenance: 'test',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    },
  } as UnitExplainerResponse
}

function PaneHarness({
  hasMaterial = false,
  onAppendToNote = vi.fn(),
  recreateAppendCallback = false,
  modelBlockedReason = null,
  showModelBlocker = false,
  onOpenNote,
  inFlightGeneration = null,
}: {
  hasMaterial?: boolean
  onAppendToNote?: (text: string) => boolean | void
  recreateAppendCallback?: boolean
  modelBlockedReason?: ModelUnavailableReason | null
  showModelBlocker?: boolean
  onOpenNote?: () => void
  inFlightGeneration?: StudyThreadBundle['explainerGeneration']
}) {
  // 原文对照的开合由宿主持有（线程页 / 工作区标签各一份），这里模拟宿主。
  const [sourceOpen, setSourceOpen] = useState(false)
  useExplainerCache(THREAD.id)
  const appendHandler = recreateAppendCallback
    ? (text: string) => onAppendToNote(text)
    : onAppendToNote
  return (
    <ThreadExplainPane
      sourceOpen={sourceOpen}
      onSourceOpenChange={setSourceOpen}
      thread={THREAD}
      sourceState={
        hasMaterial
          ? {
              status: 'ready',
              source: { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null },
              detail: null,
            }
          : { status: 'none', source: null, detail: null }
      }
      modelBlockedReason={modelBlockedReason}
      showModelBlocker={showModelBlocker}
      onOpenNote={onOpenNote}
      onBindSource={vi.fn().mockResolvedValue(undefined)}
      onAppendToNote={appendHandler}
      inFlightGeneration={inFlightGeneration}
    />
  )
}

function renderPane(
  hasMaterialOrOptions:
    | boolean
    | {
        hasMaterial?: boolean
        inFlightGeneration?: StudyThreadBundle['explainerGeneration']
      } = false,
  onAppendToNote?: (text: string) => boolean | void,
  recreateAppendCallback = false,
) {
  const options =
    typeof hasMaterialOrOptions === 'boolean'
      ? { hasMaterial: hasMaterialOrOptions }
      : hasMaterialOrOptions
  return render(
    <MemoryRouter>
      <PaneHarness
        hasMaterial={options.hasMaterial ?? false}
        inFlightGeneration={options.inFlightGeneration ?? null}
        onAppendToNote={onAppendToNote}
        recreateAppendCallback={recreateAppendCallback}
      />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  paneContentStore.resetForTests()
  threadWorkbenchBridge.resetForTests()
  getExplanationMock.mockReset()
  generateExplanationMock.mockReset()
  cancelSessionMock.mockReset()
  resumeGenerationMock.mockReset()
  cancelSessionMock.mockResolvedValue({
    sessionId: 'exs_cancelled',
    state: 'cancelled',
    artifactId: null,
    artifactRevision: null,
    forceInteractive: false,
    regenerate: false,
    errorCode: 'RUN_CANCELLED',
    errorMessage: null,
    createdAt: 't',
    updatedAt: 't',
    finishedAt: 't',
  })
  getArtifactMock.mockReset()
  listArtifactsMock.mockReset()
  listArtifactsMock.mockResolvedValue([])
})

describe('ThreadExplainPane 内容状态（#189）', () => {
  it('未生成时只给一个主操作，生成成功后进入已就绪', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
    generateExplanationMock.mockResolvedValue(explainerResponse('新生成的讲解'))

    renderPane()

    const generate = await screen.findByRole('button', { name: '生成本节讲解' })
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('idle')

    fireEvent.click(generate)

    expect(await screen.findByText('新生成的讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('ready')
  })

  it('有绑定资料且未生成 AI 讲解时提供「查看原文对照」次按钮，点后展开并收起次按钮', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))

    renderPane(true)

    expect(
      await screen.findByText('尚未生成 AI 讲解；你可以先展开「原文对照」直接阅读，或在配置模型后生成讲解。'),
    ).toBeInTheDocument()
    const generateBtn = screen.getByRole('button', { name: '生成本节讲解' })
    expect(generateBtn).toBeEnabled()
    const viewSourceBtn = screen.getByRole('button', { name: '查看原文对照' })
    expect(viewSourceBtn.className).not.toContain('bg-[var(--primary)]')

    fireEvent.click(viewSourceBtn)
    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()
  })

  it('生成中保留旧内容，并在窗格内说明正在生成新版本', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    let resolveGenerate: (value: UnitExplainerResponse) => void = () => undefined
    generateExplanationMock.mockReturnValue(
      new Promise<UnitExplainerResponse>((resolve) => {
        resolveGenerate = resolve
      }),
    )

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    expect(await screen.findByTestId('explainer-regenerating')).toBeInTheDocument()
    // 旧内容没有被清空
    expect(screen.getByText('旧讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('generating')

    resolveGenerate(explainerResponse('新讲解'))
    expect(await screen.findByText('新讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-regenerating')).not.toBeInTheDocument()
  })

  it('首次生成时先画出已经可以读的那一段，收敛后换成正式讲解（#1230）', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
    let resolveGenerate: (value: UnitExplainerResponse) => void = () => undefined
    generateExplanationMock.mockImplementation(
      (_input, options) =>
        new Promise<UnitExplainerResponse>((resolve) => {
          resolveGenerate = resolve
          options?.onPreview?.({ title: '二分查找的边界', text: '取中点比较，按结果缩小范围。' })
        }),
    )

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '生成本节讲解' }))

    const preview = await screen.findByTestId('explainer-live-preview')
    expect(within(preview).getByTestId('explainer-live-preview-title')).toHaveTextContent(
      '二分查找的边界',
    )
    expect(within(preview).getByText('取中点比较，按结果缩小范围。')).toBeInTheDocument()
    // 预览还没有经过正式校验：它不会被当成已发布的讲解，也不会挂沙箱 iframe。
    expect(within(preview).queryByTitle(/讲解/u)).not.toBeInTheDocument()

    resolveGenerate(explainerResponse('正式讲解正文'))

    expect(await screen.findByText('正式讲解正文')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-live-preview')).not.toBeInTheDocument()
  })

  it('生成中取消时预览立刻消失（#1230）', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
    cancelSessionMock.mockResolvedValue({
      sessionId: 'exs_running',
      state: 'cancelled',
      artifactId: null,
      artifactRevision: null,
      forceInteractive: false,
      regenerate: false,
      errorCode: 'RUN_CANCELLED',
      errorMessage: null,
      createdAt: 't',
      updatedAt: 't',
      finishedAt: 't',
    })
    generateExplanationMock.mockImplementation(
      (_input, options) =>
        new Promise<UnitExplainerResponse>((_resolve, reject) => {
          options?.onSession?.({
            sessionId: 'exs_running',
            state: 'running',
            artifactId: null,
            artifactRevision: null,
            forceInteractive: false,
            regenerate: false,
            errorCode: null,
            errorMessage: null,
            createdAt: 't',
            updatedAt: 't',
            finishedAt: null,
          })
          options?.onPreview?.({ title: '二分查找的边界', text: '取中点比较。' })
          options?.signal?.addEventListener('abort', () =>
            reject(new DOMException('讲解生成已取消。', 'AbortError')),
          )
        }),
    )

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '生成本节讲解' }))
    const preview = await screen.findByTestId('explainer-live-preview')
    expect(within(preview).getByText('取中点比较。')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-live-preview-cancel'))

    await waitFor(() =>
      expect(screen.queryByTestId('explainer-live-preview')).not.toBeInTheDocument(),
    )
    expect(cancelSessionMock).toHaveBeenCalledWith('exs_running')
  })

  it('取消生成会取消后端那次会话，而不只是停掉本地轮询', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    let abortSeen: AbortSignal | null = null
    generateExplanationMock.mockImplementation(
      (_input, options) =>
        new Promise<UnitExplainerResponse>((_resolve, reject) => {
          abortSeen = options?.signal ?? null
          options?.signal?.addEventListener('abort', () =>
            reject(new DOMException('讲解生成已取消。', 'AbortError')),
          )
          options?.onSession?.({
            sessionId: 'exs_running',
            state: 'running',
            artifactId: null,
            artifactRevision: null,
            forceInteractive: false,
            regenerate: false,
            errorCode: null,
            errorMessage: null,
            createdAt: 't',
            updatedAt: 't',
            finishedAt: null,
          })
        }),
    )

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-regenerating')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-cancel-generate'))

    // 后端那次会话必须真的被取消：只 abort 本地请求会留下一次在跑的生成。
    await waitFor(() => {
      expect(cancelSessionMock).toHaveBeenCalledWith('exs_running')
    })
    expect(abortSeen).not.toBeNull()
    // 取消不是失败：旧内容仍在，也不出现失败条。
    expect(screen.getByText('旧讲解')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('explainer-failure')).not.toBeInTheDocument()
    })
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('ready')
  })

  it('刷新后重新挂载会接上还在跑的那次生成，不需要用户再点一次', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))
    const resumeGate: { resolve?: (value: UnitExplainerResponse) => void } = {}
    resumeGenerationMock.mockImplementation(
      (_sessionId, _input, options) => {
        options?.onSession?.({
          sessionId: 'exs_backend_running',
          state: 'running',
          artifactId: null,
          artifactRevision: null,
          forceInteractive: false,
          regenerate: false,
          errorCode: null,
          errorMessage: null,
          createdAt: 't',
          updatedAt: 't',
          finishedAt: null,
        })
        return new Promise<UnitExplainerResponse>((resolve) => {
          resumeGate.resolve = resolve
        })
      },
    )

    renderPane({
      inFlightGeneration: {
        sessionId: 'exs_backend_running',
        state: 'running',
        forceInteractive: false,
        regenerate: false,
        startedAt: 't',
      },
    })

    // 没有点击生成，面板自己进入生成中并显示取消入口：后端那次真的还在跑。
    expect(await screen.findByTestId('explainer-cancel-generate')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('generating')

    resumeGate.resolve?.(explainerResponse('恢复出来的讲解'))

    expect(await screen.findByText('恢复出来的讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('ready')
    // 用户没有点，就不该替他去开一次新的模型调用。
    expect(generateExplanationMock).not.toHaveBeenCalled()
    expect(resumeGenerationMock).toHaveBeenCalledWith(
      'exs_backend_running',
      { studyThreadId: THREAD.id },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })

  it('没有在途生成时挂载不会去恢复，也不会发额外请求', async () => {
    getExplanationMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404))

    renderPane()

    expect(await screen.findByRole('button', { name: '生成本节讲解' })).toBeInTheDocument()
    expect(resumeGenerationMock).not.toHaveBeenCalled()
    expect(generateExplanationMock).not.toHaveBeenCalled()
  })

  it('每一次点击都有自己的请求键，重试同一次点击复用同一个键', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    generateExplanationMock.mockRejectedValueOnce(new Error('请求超时 (15000ms)'))
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('重试后的讲解'))
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('又点了一次'))

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-failure')).toBeInTheDocument()
    const firstKey = generateExplanationMock.mock.calls[0][0].idempotencyKey
    expect(firstKey).toEqual(expect.any(String))

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重试后的讲解')).toBeInTheDocument()
    const retryKey = generateExplanationMock.mock.calls[1][0].idempotencyKey
    expect(retryKey).toBe(firstKey)

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByText('又点了一次')).toBeInTheDocument()
    const thirdKey = generateExplanationMock.mock.calls[2][0].idempotencyKey
    expect(thirdKey).not.toBe(firstKey)
  })

  it('明确失败后重试用新键，不被同键重放永远卡在同一条失败', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    generateExplanationMock.mockRejectedValueOnce(
      new ExplainerGenerationUnproductive({
        sessionId: 'exs_failed',
        state: 'failed',
        artifactId: null,
        artifactRevision: null,
        forceInteractive: false,
        regenerate: false,
        errorCode: 'PROVIDER_UNAVAILABLE',
        errorMessage: '这次讲解生成失败，旧版本仍然可以阅读。',
        createdAt: 't',
        updatedAt: 't',
        finishedAt: 't',
      }),
    )
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('重试成功的新讲解'))

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-failure')).toBeInTheDocument()
    const failedKey = generateExplanationMock.mock.calls[0][0].idempotencyKey

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重试成功的新讲解')).toBeInTheDocument()

    // 会话已经给出明确结论，那个键不能再用来「重试」：后端只会重放原失败。
    const retryKey = generateExplanationMock.mock.calls[1][0].idempotencyKey
    expect(retryKey).not.toBe(failedKey)
  })

  it('中断的会话重试也用新键', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    generateExplanationMock.mockRejectedValueOnce(
      new ExplainerGenerationUnproductive({
        sessionId: 'exs_interrupted',
        state: 'interrupted',
        artifactId: null,
        artifactRevision: null,
        forceInteractive: false,
        regenerate: false,
        errorCode: 'RUN_INTERRUPTED',
        errorMessage: '后端重启时这次讲解生成尚未完成。',
        createdAt: 't',
        updatedAt: 't',
        finishedAt: 't',
      }),
    )
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('重启后重试成功的讲解'))

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-failure')).toBeInTheDocument()
    const firstKey = generateExplanationMock.mock.calls[0][0].idempotencyKey

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重启后重试成功的讲解')).toBeInTheDocument()

    expect(generateExplanationMock.mock.calls[1][0].idempotencyKey).not.toBe(firstKey)
  })

  it('取消只取消这一次生成，不碰另一个窗口刚发起的更新', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    generateExplanationMock.mockImplementation(
      (_input, options) => {
        options?.onSession?.({
          sessionId: 'exs_mine',
          state: 'running',
          artifactId: null,
          artifactRevision: null,
          forceInteractive: false,
          regenerate: false,
          errorCode: null,
          errorMessage: null,
          createdAt: 't',
          updatedAt: 't',
          finishedAt: null,
        })
        return new Promise<UnitExplainerResponse>(() => {})
      },
    )

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-cancel-generate')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-cancel-generate'))

    await waitFor(() => {
      expect(cancelSessionMock).toHaveBeenCalledWith('exs_mine')
    })
    // 关键：只按这一个 id 取消，没有去读「最近一次」——那会取消别人发起的更新。
    expect(cancelSessionMock).toHaveBeenCalledTimes(1)
  })

  it('取消比会话 id 先到时，等 id 返回再精确取消那一次', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    const gate: { deliver?: () => void } = {}
    generateExplanationMock.mockImplementation(
      (_input, options) =>
        new Promise<UnitExplainerResponse>((_resolve, reject) => {
          options?.signal?.addEventListener('abort', () =>
            reject(new DOMException('讲解生成已取消。', 'AbortError')),
          )
          gate.deliver = () => {
            options?.onSession?.({
              sessionId: 'exs_late',
              state: 'running',
              artifactId: null,
              artifactRevision: null,
              forceInteractive: false,
              regenerate: false,
              errorCode: null,
              errorMessage: null,
              createdAt: 't',
              updatedAt: 't',
              finishedAt: null,
            })
          }
        }),
    )

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-cancel-generate')).toBeInTheDocument()

    // start 还没返回：这一拍没有 id 可用，不能靠猜。
    fireEvent.click(screen.getByTestId('explainer-cancel-generate'))
    expect(cancelSessionMock).not.toHaveBeenCalled()

    gate.deliver?.()

    await waitFor(() => {
      expect(cancelSessionMock).toHaveBeenCalledWith('exs_late')
    })
  })

  it('取消没能送达时显示真实状态，而不是假装已取消', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    generateExplanationMock.mockImplementation(
      (_input, options) => {
        options?.onSession?.({
          sessionId: 'exs_mine',
          state: 'running',
          artifactId: null,
          artifactRevision: null,
          forceInteractive: false,
          regenerate: false,
          errorCode: null,
          errorMessage: null,
          createdAt: 't',
          updatedAt: 't',
          finishedAt: null,
        })
        return new Promise<UnitExplainerResponse>(() => {})
      },
    )
    cancelSessionMock.mockRejectedValueOnce(new Error('连不上后端'))

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    expect(await screen.findByTestId('explainer-cancel-generate')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-cancel-generate'))

    expect(await screen.findByTestId('explainer-failure')).toBeInTheDocument()
    expect(screen.getByText('旧讲解')).toBeInTheDocument()
  })

  it('重新发起生成后，上一次的回调不许写进面板', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    const gates: { first?: (value: UnitExplainerResponse) => void } = {}
    let call = 0
    generateExplanationMock.mockImplementation(() => {
      call += 1
      return new Promise<UnitExplainerResponse>((resolve) => {
        if (call === 1) gates.first = resolve
      })
    })

    renderPane()
    expect(await screen.findByText('旧讲解')).toBeInTheDocument()

    // 第一次生成在飞；用户取消后重新点一次，这是「新的一次」。
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    await waitFor(() => expect(generateExplanationMock).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByTestId('explainer-cancel-generate'))
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    await waitFor(() => expect(generateExplanationMock).toHaveBeenCalledTimes(2))

    // 属于上一次生成的结果迟到：它不许把面板写成那一次的内容。
    gates.first?.(explainerResponse('过期的旧结果'))

    await waitFor(() => {
      expect(screen.queryByText('过期的旧结果')).not.toBeInTheDocument()
    })
    expect(screen.getByText('旧讲解')).toBeInTheDocument()
  })

  it('失败时保留已有讲解、给出重试，且不显示原始 HTTP 文案', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))
    generateExplanationMock.mockRejectedValueOnce(new Error('请求超时 (15000ms)'))
    generateExplanationMock.mockResolvedValueOnce(explainerResponse('重试后的讲解'))

    renderPane()
    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'message')
    expect(alert).toHaveTextContent('生成讲解失败，已有内容已保留，可重试。')
    expect(alert).not.toHaveTextContent('15000')
    expect(screen.getByText('已经生成的讲解')).toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('failed')

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重试后的讲解')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByTestId('explainer-failure')).not.toBeInTheDocument()
    })
  })

  it('模型未配置时复用 ModelGuidance 的文案与设置入口', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError('MODEL_NOT_CONFIGURED', '还没有可用的模型。', 503),
    )

    renderPane()
    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    expect(alert).toHaveTextContent('还没有可用的模型')
    const link = screen.getByRole('link', { name: /去设置/ })
    expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
  })

  it('读缓存期间只显示读取中，不把未生成当结果', async () => {
    getExplanationMock.mockReturnValue(new Promise<UnitExplainerResponse>(() => undefined))

    renderPane()

    expect(await screen.findByText('正在读取本节讲解…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(paneContentStore.read(THREAD.id).explain.phase).toBe('loading')
  })

  it('首次生成没有可用模型：给出设置入口，不显示任何讲解内容', async () => {
    // #391：后端不再写入替代工件，所以第一次生成就是一次失败 + 引导。
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError(
        'MODEL_NOT_CONFIGURED',
        '还没有可用的模型：请到设置的「AI 与模型」添加并选中一个可用的提供商，再回到这里重试。',
        503,
      ),
    )

    renderPane()
    fireEvent.click(await screen.findByRole('button', { name: '生成本节讲解' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    const link = screen.getByRole('link', { name: /去设置/ })
    expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
    // 没有任何内容被造出来冒充讲解。
    expect(paneContentStore.read(THREAD.id).explain.explainer).toBeNull()
    expect(screen.queryByTestId('explainer-legacy-fallback')).not.toBeInTheDocument()
    expect(screen.getByTestId('explainer-model-blocked-local')).toHaveTextContent('模型暂不可用')
    expect(screen.queryByTestId('explainer-no-material')).not.toBeInTheDocument()
    expect(screen.queryByText(/讲解基于一般知识/)).not.toBeInTheDocument()
  })

  it('讲解正文渲染加粗与行内代码，且 summary 与首个降级块同文时只显示一次', async () => {
    const summary = '**一句话定义**：DNS 把 `www.example.com` 翻译成 IP。'
    const response = explainerResponse(summary)
    response.artifact.document.fallbackBlocks = [
      { kind: 'markdown', text: `  ${summary}  ` },
      { kind: 'text', text: '另一段要点。' },
    ]
    getExplanationMock.mockResolvedValue(response)

    renderPane()

    const bold = await screen.findByText('一句话定义')
    expect(bold.tagName).toBe('STRONG')
    const code = screen.getByText('www.example.com')
    expect(code.tagName).toBe('CODE')
    expect(document.body.textContent).not.toContain('**')
    expect((document.body.textContent ?? '').split('一句话定义')).toHaveLength(2)
    expect(await screen.findByText('另一段要点。')).toBeInTheDocument()
  })

  it('旧版本写入的占位讲解仍可读，并如实标出来源', async () => {
    const legacy = explainerResponse('旧版占位讲解正文')
    legacy.provenance = 'deterministic_fallback'
    legacy.artifact.document.provenance = 'deterministic_fallback'
    getExplanationMock.mockResolvedValue(legacy)

    renderPane()

    expect(await screen.findByText('旧版占位讲解正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-legacy-fallback')
    expect(notice).toHaveTextContent('没有调用 AI 模型')
    // 下一步就在工具栏上；不需要用户去猜怎么换掉占位内容。
    expect(screen.getByRole('button', { name: '重新生成' })).toBeInTheDocument()
  })

  it('正式生成的讲解不标占位来源', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('正式讲解'))

    renderPane()

    expect(await screen.findByText('正式讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-legacy-fallback')).not.toBeInTheDocument()
  })

  it('演示被降级时在正文给出提示，不伪装成正常演示', async () => {
    const degraded = explainerResponse('降级后的可读正文')
    degraded.artifact.document.demoFallbackReason = 'param:family'
    getExplanationMock.mockResolvedValue(degraded)

    renderPane()

    expect(await screen.findByText('降级后的可读正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-degraded')
    expect(notice).toHaveTextContent('已降级为可读内容')
    expect(notice).toHaveAttribute('data-degraded-reason', 'param:family')
  })

  it('结构化降级字段驱动提示、文字替代与继续阅读入口并保留重新生成按钮（#1144）', async () => {
    const degraded = explainerResponse('降级后的可读正文')
    Object.assign(degraded.artifact.document, {
      degraded: true,
      reason: 'fallback:incomplete',
      textAlternative: '区间每次折半，可以继续阅读。',
    })
    getExplanationMock.mockResolvedValue(degraded)

    renderPane()

    expect(await screen.findByText('降级后的可读正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-degraded')
    expect(notice).toHaveAttribute('data-degraded', 'true')
    expect(notice).toHaveAttribute('data-degraded-reason', 'fallback:incomplete')
    expect(notice).toHaveTextContent('文字替代覆盖不完整')
    expect(notice).not.toHaveTextContent('fallback:incomplete')
    expect(screen.getByTestId('explainer-degraded-text-alternative')).toHaveTextContent(
      '区间每次折半，可以继续阅读。',
    )
    fireEvent.click(screen.getByTestId('explainer-degraded-continue'))
    expect(document.activeElement).toBe(screen.getByTestId('explainer-reading-body'))
    expect(screen.getByTestId('explainer-degraded-regenerate')).toBeInTheDocument()
  })
})

describe('交互讲解 iframe 头部去重（#788）', () => {
  const INTERACTIVE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
<script type="application/json" id="explainer-data">{"shape":"mechanism"}</script>
</body>
</html>`

  it('iframe 的 srcDoc 隐藏模板头部，外层 Markdown 摘要仍只有一份', async () => {
    const summary = '**说明**：这条线程没有绑定任何资料，用 `www.example.com` 演示。\n\n第二段。'
    const response = explainerResponse(summary)
    response.complexity = 'interactive'
    response.artifact.document.complexity = 'interactive'
    response.artifact.document.html = INTERACTIVE_HTML
    response.artifact.document.fallbackBlocks = [
      { kind: 'markdown', text: summary },
      { kind: 'steps', text: '1. 查缓存\n2. 问递归服务器' },
    ]
    getExplanationMock.mockResolvedValue(response)

    renderPane()

    const bold = await screen.findByText('说明')
    expect(bold.tagName).toBe('STRONG')
    expect(screen.getByText('www.example.com').tagName).toBe('CODE')
    const frame = document.querySelector('iframe') as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    const srcDoc = frame.getAttribute('srcdoc') ?? ''
    const rule = '.explainer > h1,.explainer > .summary{display:none}'
    expect(srcDoc.indexOf(rule)).toBeGreaterThanOrEqual(0)
    expect(srcDoc.indexOf(rule)).toBeLessThan(srcDoc.indexOf('</head>'))
    expect(srcDoc).toContain('id="snapshot"')
    expect(srcDoc).toContain('id="explainer-data"')
    // 外层标题与摘要都保留，且同文的首个降级块没有重复显示。
    expect(screen.getByRole('heading', { name: '本节精讲' })).toBeInTheDocument()
    expect((document.body.textContent ?? '').split('说明').length).toBe(2)
    expect(screen.getByText('查缓存')).toBeInTheDocument()
    expect(document.body.textContent ?? '').not.toContain('**')
  })
})

describe('建模理解视图：步进式讲解', () => {
  it('只显示当前讲解块，块末最多一道可重试的本地微题', async () => {
    const response = explainerResponse('本节概述')
    response.artifact.document.fallbackBlocks = [
      { kind: 'text', text: '批大小 = 16\n迭代次数 = 20' },
      { kind: 'text', text: '相关性不能直接证明因果关系。' },
    ]
    getExplanationMock.mockResolvedValue(response)
    renderPane()

    const check = await screen.findByRole('textbox', { name: /批大小/ })
    expect(screen.getAllByRole('textbox')).toEqual([check])
    expect(screen.queryByText('相关性不能直接证明因果关系。')).not.toBeInTheDocument()
    fireEvent.change(check, { target: { value: '16' } })
    fireEvent.click(screen.getByRole('button', { name: '核对答案' }))
    expect(screen.getByText('答对了')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: '下一步' }))
    expect(screen.getByText('相关性不能直接证明因果关系。')).toBeVisible()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByText('答对了')).not.toBeInTheDocument()
    expect(generateExplanationMock).not.toHaveBeenCalled()
  })
})

describe('建模理解视图：原文对照、68ch 与多模型胶囊（#216 S2）', () => {
  function artifactView(artifactId: string, title: string, summaryMarkdown: string) {
    return {
      artifactId,
      kind: 'interactive_html' as const,
      title,
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        title,
        summaryMarkdown,
        html: '',
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    }
  }

  it('只有一个已缓存讲解时不显示胶囊条', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
    ])

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-model-capsule')).not.toBeInTheDocument()
  })

  it('多份讲解 artifact 时给出胶囊条，可切到另一份再切回来', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
      { artifactId: 'art-old', artifactKind: 'interactive_html', title: '旧版模型' },
      // 非讲解内容不进候选
      { artifactId: 'art-card', artifactKind: 'openui', title: '交互卡' },
    ])
    getArtifactMock.mockResolvedValue(artifactView('art-old', '旧版模型', '旧版讲解正文'))

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    const capsule = await screen.findByTestId('explainer-model-capsule')
    expect(screen.getByTestId('explainer-model-1')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'false')
    expect(screen.queryByTestId('explainer-model-3')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-model-2'))

    expect(await screen.findByText('旧版讲解正文')).toBeInTheDocument()
    expect(getArtifactMock).toHaveBeenCalledWith('art-old', expect.anything())
    expect(screen.getByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByTestId('explainer-split-layout')).toHaveClass('grid-cols-1', 'xl:grid-cols-2')
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('本节讲解', { selector: 'p' })).toBeInTheDocument()
    expect(within(screen.getByTestId('explainer-secondary-pane')).getByText('旧版讲解正文')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-model-1'))
    expect(screen.queryByTestId('explainer-secondary-pane')).not.toBeInTheDocument()
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(capsule).toBeInTheDocument()
  })

  it('历史模型读不到时说清楚并可回到本节讲解（不白屏）', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html' },
      { artifactId: 'art-gone', artifactKind: 'interactive_html' },
    ])
    getArtifactMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '没有这份讲解', 404))

    renderPane()
    await screen.findByText('本节讲解')
    fireEvent.click(await screen.findByTestId('explainer-model-2'))

    const alert = await screen.findByTestId('explainer-model-failure')
    expect(alert).toHaveTextContent('没有这份讲解')
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('本节讲解', { selector: 'p' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '关闭图解' }))
    expect(screen.queryByTestId('explainer-secondary-pane')).not.toBeInTheDocument()
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
  })

  it('原文对照在绑定资料时可展开/收起，未绑定时隐藏且正文保持 68ch 阅读宽度', async () => {
    getExplanationMock.mockResolvedValue({
      ...explainerResponse('本节讲解'),
      artifact: {
        ...explainerResponse('本节讲解').artifact,
        document: {
          ...explainerResponse('本节讲解').artifact.document,
          fallbackBlocks: [{ kind: 'bullet', text: '要点一' }],
        },
      },
    } as UnitExplainerResponse)

    const { unmount } = renderPane(false)
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '原文对照' })).not.toBeInTheDocument()
    // 标题与正文步骤的「记入笔记」收拢为一处
    expect(screen.getAllByRole('button', { name: '记入笔记' })).toHaveLength(1)
    // 「在工作区单独打开」移至次级底部位置，位于正文之后
    const openWorkspaceBtn = screen.getByTestId('explainer-open-in-workspace')
    const articleEl = screen.getByText('本节讲解').closest('article')!
    expect(
      Boolean(articleEl.compareDocumentPosition(openWorkspaceBtn) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true)
    unmount()

    renderPane(true)

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    const toggle = screen.getByRole('button', { name: '原文对照' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('region', { name: '原文对照' })).not.toBeInTheDocument()

    fireEvent.click(toggle)

    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '收起原文对照' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    // 对照是并排信息，不是把讲解换掉
    expect(screen.getByText('本节讲解')).toBeInTheDocument()

    const article = screen.getByText('本节讲解').closest('article')
    expect(article?.className).toContain('max-w-[68ch]')

    fireEvent.click(screen.getByRole('button', { name: '收起原文对照' }))
    expect(screen.queryByRole('region', { name: '原文对照' })).not.toBeInTheDocument()
  })
})

describe('建模理解视图：右栏图解锚点（#217）', () => {
  function anchoredExplainer(artifactId: string, title: string, summaryMarkdown: string) {
    return {
      artifactId,
      kind: 'interactive_html' as const,
      title,
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'static_card',
        title,
        summaryMarkdown,
        html: '',
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    }
  }

  function openUiCard(artifactId: string, title: string) {
    return {
      ...anchoredExplainer(artifactId, title, ''),
      kind: 'openui' as const,
      rendererKind: 'openui',
      document: { kind: 'openui', nodes: [] },
    }
  }

  it('锚到交互卡时交给 OpenUI 渲染器，而不是报「这是一张交互卡」', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    getArtifactMock.mockResolvedValue(openUiCard('art-card', '二级页表对比'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-card')

    renderPane()

    const card = await screen.findByTestId('thread-openui-card')
    expect(card).toHaveAttribute('data-artifact-id', 'art-card')
    expect(screen.getByTestId('explainer-openui-anchor')).toBeInTheDocument()
    expect(screen.queryByTestId('explainer-model-failure')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-back-to-current'))

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(threadWorkbenchBridge.getArtifactAnchor(THREAD.id)).toBeNull()
  })

  it('锚到讲解工件时直接显示那一份，不必先点胶囊', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'artifact-本节讲解', artifactKind: 'interactive_html', title: '本节精讲' },
      { artifactId: 'art-anchored', artifactKind: 'interactive_html', title: '上一版模型' },
    ])
    getArtifactMock.mockResolvedValue(anchoredExplainer('art-anchored', '上一版模型', '上一版正文'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-anchored')

    renderPane()

    expect(await screen.findByText('上一版正文')).toBeInTheDocument()
    expect(getArtifactMock).toHaveBeenCalledWith('art-anchored', expect.anything())
    // 胶囊跟着锚点走：同一份选中状态，不出现第二套选择。
    expect(await screen.findByTestId('explainer-model-2')).toHaveAttribute('aria-selected', 'true')
  })

  it('锚点工件读不到时说清楚原因，并保留回到本节讲解', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    getArtifactMock.mockRejectedValue(new ArtifactApiError('RESOURCE_NOT_FOUND', '这份图解不在了', 404))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-gone')

    renderPane()

    const alert = await screen.findByTestId('explainer-model-failure')
    expect(alert).toHaveTextContent('这份图解不在了')
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('本节讲解', { selector: 'p' })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '关闭图解' }))
    expect(screen.queryByTestId('explainer-secondary-pane')).not.toBeInTheDocument()
    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
  })

  it('别的线程的锚点不会串到这一条线程', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('本节讲解'))
    threadWorkbenchBridge.openArtifact('thread-other', 'art-other')

    renderPane()

    expect(await screen.findByText('本节讲解')).toBeInTheDocument()
    expect(getArtifactMock).not.toHaveBeenCalled()
    expect(screen.queryByTestId('explainer-openui-anchor')).not.toBeInTheDocument()
  })

  it('重新生成本节讲解后回到本节讲解，不停在旧模型上', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('旧讲解'))
    getArtifactMock.mockResolvedValue(anchoredExplainer('art-old', '旧模型', '旧模型正文'))
    generateExplanationMock.mockResolvedValue(explainerResponse('新讲解'))
    threadWorkbenchBridge.openArtifact(THREAD.id, 'art-old')

    renderPane()
    expect(await screen.findByText('旧模型正文')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    expect(await screen.findByText('新讲解')).toBeInTheDocument()
    expect(threadWorkbenchBridge.getArtifactAnchor(THREAD.id)).toBeNull()
  })
})

describe('讲解面板 UI/UX 修复（#884）：动态高度、降级前置、实时快照与宽窄布局', () => {
  const INTERACTIVE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
</body>
</html>`

  function interactiveResponse(
    summary: string,
    overrides: Partial<UnitExplainerResponse['artifact']['document']> = {},
  ): UnitExplainerResponse {
    const base = explainerResponse(summary)
    base.complexity = 'interactive'
    base.artifact.document.complexity = 'interactive'
    base.artifact.document.html = INTERACTIVE_HTML
    Object.assign(base.artifact.document, overrides)
    return base
  }

  function attachFakeWindow(frame: HTMLIFrameElement) {
    const postMessage = vi.fn()
    const fakeWin = { postMessage } as unknown as Window
    Object.defineProperty(frame, 'contentWindow', {
      configurable: true,
      get: () => fakeWin,
    })
    return { fakeWin, postMessage }
  }

  it('消费 zhifan:explainer-height 动态调整高度（不透明 null origin），忽略错误来源与畸形 payload 并钳制上限', async () => {
    getExplanationMock.mockResolvedValue(interactiveResponse('交互讲解摘要'))

    const { unmount } = renderPane()

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin } = attachFakeWindow(frame)
    const otherWin = { postMessage: vi.fn() } as unknown as Window

    expect(frame.className).not.toContain('h-[720px]')
    expect(frame.style.height).toBe(`${EXPLAINER_FRAME_DEFAULT_HEIGHT}px`)

    // 交互态外层允许桌面宽屏加宽，正文摘要仍保持 68ch。
    const article = frame.closest('article')
    expect(article?.className).toContain('max-w-[56rem]')
    expect(article?.className).toContain('min-w-0')
    expect(screen.getByText('交互讲解摘要').closest('.max-w-\\[68ch\\]')).not.toBeNull()

    // 合法消息更新高度（例如 #10 十步流程卡 ~1020px 不再被 720px 截断）。
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'zhifan:explainer-height', height: 1020 },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })
    expect(frame.style.height).toBe('1020px')
    expect(frame).toHaveAttribute('data-frame-clamped', 'false')

    // 错误来源与畸形消息均忽略。
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'zhifan:explainer-height', height: 600 },
          source: otherWin,
          origin: 'null',
        }),
      )
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'zhifan:explainer-height', height: -10 },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })
    expect(frame.style.height).toBe('1020px')

    // 超上限时钳制并标记允许内滚。
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'zhifan:explainer-height', height: 3200 },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })
    expect(frame.style.height).toBe(`${EXPLAINER_FRAME_MAX_HEIGHT}px`)
    expect(frame).toHaveAttribute('data-frame-clamped', 'true')

    const removeSpy = vi.spyOn(window, 'removeEventListener')
    unmount()
    expect(removeSpy).toHaveBeenCalledWith('message', expect.any(Function))
    removeSpy.mockRestore()
  })

  it('降级提示前置到演示 iframe 上方，给出可读原因、重新生成入口及摘要控件差异提示', async () => {
    getExplanationMock.mockResolvedValue(
      interactiveResponse('下面的参数图里拖 x、y 两个滑块观察模长变化。', {
        demoFallbackReason: 'scene:relation:plot',
      }),
    )
    generateExplanationMock.mockResolvedValue(
      interactiveResponse('重新生成后的完整讲解', { demoFallbackReason: null }),
    )

    renderPane()

    const notice = await screen.findByTestId('explainer-degraded')
    const frame = screen.getByTestId('explainer-frame')
    expect(notice).toHaveAttribute('data-degraded-reason', 'scene:relation:plot')
    expect(notice).toHaveTextContent('二维图示未生成')
    expect(notice).toHaveTextContent('已降级为可读内容')
    // 降级提示必须在 iframe 之前。
    expect(
      notice.compareDocumentPosition(frame) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    const summaryHint = screen.getByTestId('explainer-summary-degraded-hint')
    expect(summaryHint).toHaveTextContent('以当前界面实际可见控件为准')

    // 点击降级提示内的重新生成入口触发重新生成。
    fireEvent.click(screen.getByTestId('explainer-degraded-regenerate'))
    expect(await screen.findByText('重新生成后的完整讲解')).toBeInTheDocument()
    expect(generateExplanationMock).toHaveBeenCalledWith(
      {
        studyThreadId: THREAD.id,
        forceInteractive: undefined,
        regenerate: true,
        idempotencyKey: expect.any(String),
      },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(screen.queryByTestId('explainer-degraded')).not.toBeInTheDocument()
    expect(screen.queryByTestId('explainer-summary-degraded-hint')).not.toBeInTheDocument()
  })

  it('顶栏「记录当前步骤到本线程笔记」通过 postMessage 请求真实状态快照，不再切片摘要', async () => {
    const onAppendToNote = vi.fn()
    getExplanationMock.mockResolvedValue(
      interactiveResponse('这是很长的讲解摘要，绝对不应该被 slice(0, 200) 当成实时演示状态。'),
    )

    renderPane(false, onAppendToNote)

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin, postMessage } = attachFakeWindow(frame)

    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))

    expect(postMessage).toHaveBeenCalledTimes(1)
    const [payload, targetOrigin] = postMessage.mock.calls[0] as [
      { type: string; requestId: string },
      string,
    ]
    expect(payload.type).toBe(EXPLAINER_SNAPSHOT_REQUEST_TYPE)
    expect(typeof payload.requestId).toBe('string')
    expect(targetOrigin).toBe('*')
    // 收到 iframe 真实快照前，绝不写入摘要切片。
    expect(onAppendToNote).not.toHaveBeenCalled()

    // 来自其他来源或错误 requestId 的旧消息必须忽略。
    const otherWin = { postMessage: vi.fn() } as unknown as Window
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '恶意来源快照',
            requestId: payload.requestId,
          },
          source: otherWin,
          origin: 'null',
        }),
      )
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '过期旧请求快照',
            requestId: 'stale-request-id',
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })
    expect(onAppendToNote).not.toHaveBeenCalled()

    // 匹配来源与 requestId 的真实快照写入笔记。
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 二次函数\n\n- 当前参数：a=2, b=-1, c=0',
            requestId: payload.requestId,
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })

    expect(onAppendToNote).toHaveBeenCalledTimes(1)
    expect(onAppendToNote).toHaveBeenCalledWith('## 二次函数\n\n- 当前参数：a=2, b=-1, c=0')
    expect(screen.getByTestId('explainer-snapshot-notice')).toHaveAttribute(
      'data-snapshot-state',
      'saved',
    )
  })

  it('顶栏请求快照超时无响应时不伪造笔记，且丢弃超时后迟到的旧响应', async () => {
    const onAppendToNote = vi.fn()
    getExplanationMock.mockResolvedValue(
      interactiveResponse('不应被写入笔记的摘要切片内容。'),
    )

    renderPane(false, onAppendToNote)

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin, postMessage } = attachFakeWindow(frame)

    vi.useFakeTimers()
    try {
      fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
      const [payload] = postMessage.mock.calls[0] as [{ requestId: string }]

      act(() => {
        vi.advanceTimersByTime(EXPLAINER_SNAPSHOT_TIMEOUT_MS + 10)
      })

      expect(onAppendToNote).not.toHaveBeenCalled()
      const notice = screen.getByTestId('explainer-snapshot-notice')
      expect(notice).toHaveAttribute('data-snapshot-state', 'unavailable')
      expect(notice).toHaveTextContent('未写入笔记')

      // 超时之后迟到的带旧 requestId 消息必须丢弃，不得偷偷写入。
      act(() => {
        window.dispatchEvent(
          new MessageEvent('message', {
            data: {
              type: 'zhifan:explainer:snapshot',
              summary: '迟到的快照',
              requestId: payload.requestId,
            },
            source: fakeWin,
            origin: 'null',
          }),
        )
      })
      expect(onAppendToNote).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('用户在 iframe 内点击自带快照按钮（无 requestId、合法 source）时正常写入笔记', async () => {
    const onAppendToNote = vi.fn()
    getExplanationMock.mockResolvedValue(interactiveResponse('交互讲解摘要'))

    renderPane(false, onAppendToNote)

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin } = attachFakeWindow(frame)

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 缓存失效\n\n- 步骤 5/10：MISS（key 已过期）',
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })

    expect(onAppendToNote).toHaveBeenCalledTimes(1)
    expect(onAppendToNote).toHaveBeenCalledWith('## 缓存失效\n\n- 步骤 5/10：MISS（key 已过期）')
  })

  it('请求快照等待期间父组件重渲染更换 onAppendToNote 引用不卡死，超时与响应均能恢复按钮', async () => {
    const onAppendToNote = vi.fn(() => true)
    getExplanationMock.mockResolvedValue(interactiveResponse('交互讲解摘要'))

    // recreateAppendCallback=true 模拟工作区 LessonTabContent 每次渲染传入新回调引用的场景。
    renderPane(true, onAppendToNote, true)

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin, postMessage } = attachFakeWindow(frame)

    vi.useFakeTimers()
    try {
      fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
      const [payload] = postMessage.mock.calls[0] as [{ requestId: string }]

      // 等待窗口内点击「原文对照」再收起，触发父组件重渲染与新 onAppendToNote 引用。
      fireEvent.click(screen.getByRole('button', { name: '原文对照' }))
      fireEvent.click(screen.getByRole('button', { name: '收起原文对照' }))

      // 在途请求未被误清理：收到匹配响应后仍正常写入并恢复按钮。
      act(() => {
        window.dispatchEvent(
          new MessageEvent('message', {
            data: {
              type: 'zhifan:explainer:snapshot',
              summary: '## 重渲染后的实时快照',
              requestId: payload.requestId,
            },
            source: fakeWin,
            origin: 'null',
          }),
        )
      })
      expect(onAppendToNote).toHaveBeenCalledWith('## 重渲染后的实时快照')
      expect(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' })).toBeEnabled()

      // 再试一次无响应超时：等待期重渲染后计时器仍兜底，不永久停在 requesting。
      fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
      fireEvent.click(screen.getByRole('button', { name: '原文对照' }))
      fireEvent.click(screen.getByRole('button', { name: '收起原文对照' }))

      act(() => {
        vi.advanceTimersByTime(EXPLAINER_SNAPSHOT_TIMEOUT_MS + 10)
      })
      expect(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' })).toBeEnabled()
      expect(screen.getByTestId('explainer-snapshot-notice')).toHaveAttribute(
        'data-snapshot-state',
        'unavailable',
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('切换模型 A→B→A 时清理旧请求与旧提示，不复现旧状态且丢弃旧 requestId 响应', async () => {
    const onAppendToNote = vi.fn(() => true)
    const currentResp = interactiveResponse('当前模型 A 摘要')
    getExplanationMock.mockResolvedValue(currentResp)
    listArtifactsMock.mockResolvedValue([
      { artifactId: currentResp.artifact.artifactId, artifactKind: 'interactive_html', title: '模型 A' },
      { artifactId: 'art-model-b', artifactKind: 'interactive_html', title: '模型 B' },
    ])
    getArtifactMock.mockResolvedValue({
      artifactId: 'art-model-b',
      kind: 'interactive_html',
      title: '模型 B',
      rendererKind: 'interactive_html',
      schemaVersion: 1,
      catalogVersion: 1,
      raw: '',
      document: {
        kind: 'interactive_html',
        complexity: 'interactive',
        title: '模型 B',
        summaryMarkdown: '模型 B 摘要',
        html: INTERACTIVE_HTML,
        fallbackBlocks: [],
        provenance: 'model',
      },
      sources: [],
      ephemeral: false,
      revision: 1,
      runId: null,
      createdAt: '2026-11-28T00:00:00Z',
      updatedAt: '2026-11-28T00:00:00Z',
    })

    renderPane(false, onAppendToNote)

    const frameA = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin: winA, postMessage: postA } = attachFakeWindow(frameA)
    await screen.findByTestId('explainer-model-2')

    // 在模型 A 发起快照请求并处于 requesting 时切到模型 B，再切回模型 A。
    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
    const [reqA] = postA.mock.calls[0] as [{ requestId: string }]

    fireEvent.click(screen.getByTestId('explainer-model-2'))
    expect(await screen.findByText('模型 B 摘要')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-model-1'))
    const frameAAgain = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin: winAAgain } = attachFakeWindow(frameAAgain)

    // 切回 A 后按钮必须立即可用，不能卡在 requesting，也不能重显旧提示。
    expect(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' })).toBeEnabled()
    expect(screen.queryByTestId('explainer-snapshot-notice')).not.toBeInTheDocument()

    // 迟到的旧 requestId 响应必须丢弃。
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '旧请求迟到快照',
            requestId: reqA.requestId,
          },
          source: winA,
          origin: 'null',
        }),
      )
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '旧请求迟到快照2',
            requestId: reqA.requestId,
          },
          source: winAAgain,
          origin: 'null',
        }),
      )
    })
    expect(onAppendToNote).not.toHaveBeenCalled()
  })

  it('onAppendToNote 返回 false（笔记未就绪/无活动笔记）时诚实提示未写入，不假报 saved', async () => {
    const onAppendToNote = vi.fn(() => false)
    getExplanationMock.mockResolvedValue(interactiveResponse('交互讲解摘要'))

    renderPane(false, onAppendToNote)

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const { fakeWin, postMessage } = attachFakeWindow(frame)

    fireEvent.click(screen.getByRole('button', { name: '记录当前步骤到本线程笔记' }))
    const [payload] = postMessage.mock.calls[0] as [{ requestId: string }]

    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'zhifan:explainer:snapshot',
            summary: '## 演示实时状态',
            requestId: payload.requestId,
          },
          source: fakeWin,
          origin: 'null',
        }),
      )
    })

    expect(onAppendToNote).toHaveBeenCalledWith('## 演示实时状态')
    const notice = screen.getByTestId('explainer-snapshot-notice')
    expect(notice).toHaveAttribute('data-snapshot-state', 'write-failed')
    expect(notice).toHaveTextContent('未能写入笔记')
    expect(notice).not.toHaveTextContent('已将当前演示状态记入笔记')
  })

  it('未生成讲解前隐藏「换种直觉讲」快捷芯片，生成后恢复展示 (#1221)', async () => {
    getExplanationMock.mockRejectedValueOnce(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    const { unmount } = renderPane(false)
    const bar = await screen.findByTestId('explain-coach-quick-actions')
    await waitFor(() => {
      expect(within(bar).queryByRole('button', { name: '换种直觉讲' })).toBeNull()
    })
    expect(within(bar).getByRole('button', { name: '举个边界反例' })).toBeInTheDocument()
    expect(within(bar).getByRole('button', { name: '带我推一遍' })).toBeInTheDocument()
    unmount()

    getExplanationMock.mockResolvedValueOnce(interactiveResponse('已有讲解'))
    renderPane(false)
    const barAfter = await screen.findByTestId('explain-coach-quick-actions')
    expect(await within(barAfter).findByRole('button', { name: '换种直觉讲' })).toBeInTheDocument()
  })
})

describe('无模型降级：原文优先、配置次要（#946）', () => {
  function renderWithModel(options: {
    hasMaterial?: boolean
    modelBlockedReason?: ModelUnavailableReason | null
    onOpenNote?: () => void
    onAppendToNote?: (text: string) => boolean | void
  }) {
    return render(
      <MemoryRouter>
        <PaneHarness
          hasMaterial={options.hasMaterial ?? true}
          modelBlockedReason={options.modelBlockedReason ?? null}
          showModelBlocker
          onOpenNote={options.onOpenNote}
          onAppendToNote={options.onAppendToNote}
        />
      </MemoryRouter>,
    )
  }

  it('有资料且明确无模型时，原文阅读是首要动作，配置模型是次要动作，且不显示生成按钮', async () => {
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )

    renderWithModel({ hasMaterial: true, modelBlockedReason: 'no_profile' })

    const guidance = await screen.findByTestId('explainer-model-blocked')
    expect(within(guidance).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_profile',
    )
    const settings = screen.getByRole('link', { name: '去设置配置模型' })
    expect(settings).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
    expect(settings.className).not.toContain('bg-[var(--primary)]')

    const readSource = screen.getByRole('button', { name: '查看原文对照' })
    expect(readSource.className).toContain('bg-[var(--primary)]')
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(generateExplanationMock).not.toHaveBeenCalled()

    const expectedTabOrder = Array.from(
      document.querySelectorAll<HTMLElement>('button:not([disabled]), a[href]'),
    ).filter((element) => element.getAttribute('tabindex') !== '-1')
    expect(expectedTabOrder).toContain(readSource)
    expect(expectedTabOrder).toContain(settings)
    const user = userEvent.setup()
    for (const element of expectedTabOrder) {
      await user.tab()
      expect(document.activeElement).toBe(element)
    }

    fireEvent.click(readSource)
    expect(screen.getByRole('region', { name: '原文对照' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()
  })

  it('首次出题失败提示模型未配置后，不再留下重复的生成按钮', async () => {
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError('MODEL_NOT_CONFIGURED', '还没有可用的模型。', 503),
    )

    renderPane(true)

    fireEvent.click(await screen.findByRole('button', { name: '生成本节讲解' }))

    const alert = await screen.findByTestId('explainer-failure')
    expect(alert).toHaveAttribute('data-failure-kind', 'model')
    expect(screen.getAllByTestId('model-guidance')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重试生成' })).not.toBeInTheDocument()
    const readSource = screen.getByRole('button', { name: '查看原文对照' })
    expect(readSource.className).toContain('bg-[var(--primary)]')
  })

  it('自由线程无资料时不展示原文或章节指引，可记下理解并进入模型设置', async () => {
    getExplanationMock.mockRejectedValue(
      new ArtifactApiError('RESOURCE_NOT_FOUND', '没有缓存', 404),
    )
    const onOpenNote = vi.fn()

    renderWithModel({ hasMaterial: false, modelBlockedReason: 'no_active_provider', onOpenNote })

    const guidance = await screen.findByTestId('explainer-model-blocked')
    expect(within(guidance).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_active_provider',
    )
    const settings = screen.getByRole('link', { name: '去设置选择' })
    expect(settings).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)

    expect(screen.queryByRole('button', { name: '原文对照' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文对照' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '去绑定资料' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '生成本节讲解' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('explainer-no-material')).not.toBeInTheDocument()
    expect(screen.queryByText(/讲解基于一般知识/)).not.toBeInTheDocument()
    expect(guidance).toHaveTextContent('还没有选择 Agent 使用的提供商')

    const noteButton = screen.getByRole('button', { name: '记下我的理解' })
    noteButton.focus()
    expect(document.activeElement).toBe(noteButton)
    fireEvent.click(noteButton)
    expect(onOpenNote).toHaveBeenCalledTimes(1)
    expect(generateExplanationMock).not.toHaveBeenCalled()
  })

  it('已有讲解在模型未配置时仍可阅读和记入笔记，只收起会调用模型的生成入口', async () => {
    const onAppendToNote = vi.fn(() => true)
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))

    renderWithModel({
      hasMaterial: true,
      modelBlockedReason: 'no_credential',
      onAppendToNote,
    })

    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重新生成' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '转为可交互演示' })).not.toBeInTheDocument()
    const guidance = await screen.findByTestId('explainer-model-blocked')
    expect(within(guidance).getByTestId('model-guidance')).toHaveAttribute(
      'data-model-reason',
      'no_credential',
    )

    fireEvent.click(screen.getByRole('button', { name: '记入笔记' }))
    expect(onAppendToNote).toHaveBeenCalledWith('【本节精讲】\n已经生成的讲解')
  })

  it('密钥错误与未配置分开：运行时认证失败沿用领域错误和重试，不显示无模型引导', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已经生成的讲解'))
    generateExplanationMock
      .mockRejectedValueOnce(
        new ArtifactApiError('AUTH_INVALID', 'Provider 拒绝了这组凭据，请检查 API Key', 401),
      )
      .mockResolvedValueOnce(explainerResponse('重试后的讲解'))

    renderPane(false)

    expect(await screen.findByText('已经生成的讲解')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))

    const failure = await screen.findByTestId('explainer-failure')
    expect(failure).toHaveAttribute('data-failure-kind', 'message')
    expect(failure).toHaveTextContent('Provider 拒绝了这组凭据')
    expect(screen.queryByTestId('model-guidance')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重试生成' }))
    expect(await screen.findByText('重试后的讲解')).toBeInTheDocument()
  })

  it('已有降级讲解且模型明确阻塞时保留降级说明，不给必然失败的重新生成演示', async () => {
    const degraded = explainerResponse('降级后的可读正文')
    degraded.artifact.document.demoFallbackReason = 'param:family'
    getExplanationMock.mockResolvedValue(degraded)

    renderWithModel({ hasMaterial: true, modelBlockedReason: 'no_profile' })

    expect(await screen.findByText('降级后的可读正文')).toBeInTheDocument()
    const notice = screen.getByTestId('explainer-degraded')
    expect(notice).toHaveAttribute('data-degraded-reason', 'param:family')
    expect(within(notice).queryByTestId('explainer-degraded-regenerate')).not.toBeInTheDocument()
    expect(
      within(notice).queryByRole('button', { name: '重新生成演示' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重新生成' })).not.toBeInTheDocument()
  })

  it('非模型错误在能力就绪时保留重试，模型明确阻塞后收起必然失败的模型重试入口', async () => {
    getExplanationMock.mockResolvedValue(explainerResponse('已有讲解'))
    generateExplanationMock.mockRejectedValue(
      new ArtifactApiError('AUTH_INVALID', 'Provider 拒绝了这组凭据，请检查 API Key', 401),
    )

    const view = (modelBlockedReason: ModelUnavailableReason | null) => (
      <MemoryRouter>
        <PaneHarness
          hasMaterial
          modelBlockedReason={modelBlockedReason}
          showModelBlocker
        />
      </MemoryRouter>
    )
    const { rerender } = render(view(null))
    expect(await screen.findByText('已有讲解')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '重新生成' }))
    const failure = await screen.findByTestId('explainer-failure')
    expect(failure).toHaveAttribute('data-failure-kind', 'message')
    expect(within(failure).getByRole('button', { name: '重试生成' })).toBeInTheDocument()

    rerender(view('no_profile'))
    expect(
      within(screen.getByTestId('explainer-failure')).queryByRole('button', { name: '重试生成' }),
    ).not.toBeInTheDocument()
  })
})

const SVG_TREE_HTML = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>.explainer{}</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="panel" role="img" aria-label="二叉搜索树">
<svg class="flow" viewBox="0 0 720 420" width="100%"><rect x="290" y="20" width="140" height="44"></rect><text x="360" y="48">根结点 8</text></svg>
</div>
</div>
<script type="application/json" id="explainer-data">{"shape":"svg_visualization","title":"二叉搜索树","summary":"根结点与左右子树。","snapshotTemplate":"## {title}"}</script>
<script>window.__svgBridge = true</script>
</body>
</html>`

const SVG_TREE_PLAN = {
  needed: true,
  type: 'inline_svg',
  medium: 'inline_svg',
  genre: '树/层级关系图',
  rationale: '节点连线比纯文字更适合展示层级。',
  learningIntent: '看懂根结点与左右子树。',
}

describe('建模理解视图：模型显性 SVG 图解（#1017）', () => {
  it('树/层级 SVG 在学习线程页用同一沙箱 iframe 渲染且计划元数据可回查', async () => {
    const response = explainerResponse('根结点 8 分出左右子树。')
    response.complexity = 'interactive'
    response.artifact.document.complexity = 'interactive'
    response.artifact.document.html = SVG_TREE_HTML
    response.artifact.document.demoShape = 'svg'
    response.artifact.document.visualization = SVG_TREE_PLAN
    getExplanationMock.mockResolvedValue(response)

    renderPane()

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(frame.getAttribute('srcdoc')).toContain('<svg class="flow" viewBox="0 0 720 420"')
    expect(frame.getAttribute('srcdoc')).toContain('根结点 8')

    const article = frame.closest('article')
    expect(article).toHaveAttribute('data-visualization-needed', 'true')
    expect(article).toHaveAttribute('data-visualization-genre', '树/层级关系图')
    expect(article).toHaveAttribute('data-visualization-medium', 'inline_svg')
    expect(screen.getByText('根结点 8 分出左右子树。')).toBeInTheDocument()
  })

  it('开启 syncCentralContext 时即使 activeTabByThread 为空也同步中央工件与步骤（#1055）', async () => {
    const response = explainerResponse('根结点 8 分出左右子树。')
    response.complexity = 'interactive'
    response.artifact.document.complexity = 'interactive'
    response.artifact.document.html = SVG_TREE_HTML
    response.artifact.document.demoShape = 'svg'
    response.artifact.document.visualization = SVG_TREE_PLAN
    getExplanationMock.mockResolvedValue(response)

    function SyncHarness() {
      useExplainerCache('thread-sync-1')
      return (
        <ThreadExplainPane
          thread={{ ...THREAD, id: 'thread-sync-1' }}
          sourceState={{
            status: 'ready',
            source: { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null },
            detail: null,
          }}
          onBindSource={vi.fn()}
          onAppendToNote={vi.fn()}
          sourceOpen={false}
          onSourceOpenChange={vi.fn()}
          syncCentralContext
        />
      )
    }
    render(
      <MemoryRouter>
        <SyncHarness />
      </MemoryRouter>,
    )

    const frame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    expect(threadWorkbenchBridge.getTabForThread('thread-sync-1')).toBeNull()
    expect(threadWorkbenchBridge.getCentralWorkbench('thread-sync-1')).toMatchObject({
      threadId: 'thread-sync-1',
      tab: 'explainer',
      artifact: expect.objectContaining({
        artifactId: response.artifact.artifactId,
        kind: 'interactive_html',
      }),
    })

    const fakeWin = {} as Window
    Object.defineProperty(frame, 'contentWindow', { value: fakeWin, configurable: true })
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          source: fakeWin,
          origin: 'null',
          data: {
            type: 'zhifan:explainer:state',
            snapshot: {
              title: '树结构',
              step: 2,
              total: 3,
              label: '访问右子树',
              text: '节点 10。',
              page: 4,
            },
          },
        }),
      )
    })

    expect(threadWorkbenchBridge.getCentralWorkbench('thread-sync-1')?.artifact?.currentStep).toEqual({
      step: 2,
      total: 3,
      label: '访问右子树',
      text: '节点 10。',
      page: 4,
    })
  })

  it('副栏图解加载与失败不清空主栏，重试可恢复，关闭后保留主栏步骤与 iframe 实例（#1057）', async () => {
    const response = explainerResponse('主栏讲解摘要')
    response.complexity = 'interactive'
    response.artifact.document.complexity = 'interactive'
    response.artifact.document.html = SVG_TREE_HTML
    response.artifact.document.demoShape = 'svg'
    response.artifact.document.visualization = SVG_TREE_PLAN
    getExplanationMock.mockResolvedValue(response)

    let rejectFirst!: (reason: unknown) => void
    getArtifactMock
      .mockImplementationOnce(
        () => new Promise((_, reject) => {
          rejectFirst = reject
        }),
      )
      .mockResolvedValueOnce({
        artifactId: 'art-side',
        kind: 'interactive_html',
        rendererKind: 'interactive_html',
        revision: 1,
        title: '副栏图解标题',
        document: {
          complexity: 'static_card',
          html: '',
          summaryMarkdown: '副栏正文内容',
          fallbackBlocks: [],
          provenance: 'model',
          demoFallbackReason: null,
        },
        sources: [],
        createdAt: '2026-12-20T00:00:00Z',
        updatedAt: '2026-12-20T00:00:00Z',
      } as never)

    function SplitHarness() {
      useExplainerCache('thread-split-1')
      return (
        <ThreadExplainPane
          thread={{ ...THREAD, id: 'thread-split-1' }}
          sourceState={{
            status: 'ready',
            source: { documentId: 'doc-1', learningUnitId: 'lu-1', chunkId: null },
            detail: null,
          }}
          onBindSource={vi.fn()}
          onAppendToNote={vi.fn()}
          sourceOpen={false}
          onSourceOpenChange={vi.fn()}
          syncCentralContext
        />
      )
    }

    render(
      <MemoryRouter>
        <SplitHarness />
      </MemoryRouter>,
    )

    const primaryFrame = (await screen.findByTestId('explainer-frame')) as HTMLIFrameElement
    const fakeWin = {} as Window
    Object.defineProperty(primaryFrame, 'contentWindow', { value: fakeWin, configurable: true })
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          source: fakeWin,
          origin: 'null',
          data: {
            type: 'zhifan:explainer:state',
            snapshot: { title: '主栏', step: 2, total: 4, label: '主步骤', text: '主栏停在第二步', page: 2 },
          },
        }),
      )
    })

    act(() => {
      threadWorkbenchBridge.openArtifact('thread-split-1', 'art-side')
    })

    expect(await screen.findByTestId('explainer-secondary-pane')).toHaveTextContent('正在读取这个图解…')
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('主栏讲解摘要')).toBeInTheDocument()
    expect(screen.getByTestId('explainer-frame')).toBe(primaryFrame)

    act(() => {
      rejectFirst(new ArtifactApiError('NETWORK_ERROR', '图解读取超时', 503))
    })

    const failure = await screen.findByTestId('explainer-model-failure')
    expect(failure).toHaveTextContent('图解读取超时')
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('主栏讲解摘要')).toBeInTheDocument()

    fireEvent.click(within(failure).getByRole('button', { name: '重试读取' }))
    expect(await screen.findByText('副栏正文内容')).toBeInTheDocument()
    expect(within(screen.getByTestId('explainer-primary-pane')).getByText('主栏讲解摘要')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('explainer-back-to-current'))
    expect(screen.queryByTestId('explainer-secondary-pane')).not.toBeInTheDocument()
    expect(screen.getByTestId('explainer-frame')).toBe(primaryFrame)
    expect(threadWorkbenchBridge.getCentralWorkbench('thread-split-1')?.artifact?.currentStep).toEqual({
      step: 2,
      total: 4,
      label: '主步骤',
      text: '主栏停在第二步',
      page: 2,
    })
  })
})
