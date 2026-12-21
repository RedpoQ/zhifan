/**
 * Mermaid 隔离渲染 Worker：宿主只通过 postMessage 传递源码与结果，
 * Worker 内执行确定性 Mermaid 渲染并在异常时回传诊断，不阻塞 UI 线程。
 */

import { renderMermaidDeterministic, type MermaidRenderResult } from './renderer'

export type MermaidWorkerRequest = {
  id: string
  source: string
}

export type MermaidWorkerResponse = {
  id: string
  result: MermaidRenderResult
}

type WorkerScope = {
  onmessage: ((event: MessageEvent<MermaidWorkerRequest>) => void) | null
  postMessage: (message: MermaidWorkerResponse) => void
}

const scope = globalThis as unknown as WorkerScope

scope.onmessage = (event: MessageEvent<MermaidWorkerRequest>) => {
  const { id, source } = event.data
  renderMermaidDeterministic(source)
    .then((result) => scope.postMessage({ id, result }))
    .catch((error: unknown) => {
      const message = error instanceof Error ? error.message : String(error)
      scope.postMessage({
        id,
        result: {
          ok: false,
          diagnostic: { code: 'render_failed', message, textAlternative: source },
        },
      })
    })
}
