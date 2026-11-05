/**
 * 交互内容视图（注册为 `openui` 内容类型）。
 *
 * 渲染零请求：组件只调用 `runtime.dispatch`（本地状态或提交回调），不 import
 * 任何客户端；artifact 与提交都由宿主注入。
 * 不兼容/非法内容只降级为只读说明，不整页崩溃。
 */

import { useSyncExternalStore } from 'react'

import { OpenUIBlock } from './renderers'
import { isOpenUIAdapter, type OpenUIAdapter, type OpenUISnapshot } from './openui-adapter'
import { MissingResourceView } from '../MissingResourceView'
import type { TabRendererProps } from '../registry'
import { contentKindLabel, type ContentRef } from '@/lib/workspace/content-ref'
import { defaultResourceName } from '@/lib/workspace/context-envelope'
import type { OpenUIAnswer } from '@/lib/workspace/openui/actions'

export function OpenUIView(props: TabRendererProps) {
  if (!isOpenUIAdapter(props.adapter)) {
    return <MissingResourceView reason="load-failed" detail="交互视图缺少适配器" />
  }
  return <OpenUIContent adapter={props.adapter} />
}

function OpenUIContent({ adapter }: { adapter: OpenUIAdapter }) {
  const runtime = adapter.openui
  const snapshot = useSyncExternalStore(runtime.subscribe, runtime.getSnapshot, runtime.getSnapshot)

  if (snapshot.status === 'idle' || snapshot.status === 'loading') {
    return (
      <p role="status" className="p-4 text-sm text-[var(--secondary)]" data-testid="openui-loading">
        正在准备交互内容…
      </p>
    )
  }

  if (snapshot.status === 'incompatible') {
    return <IncompatibleContent snapshot={snapshot} />
  }

  if (snapshot.status === 'error') {
    return (
      <div role="alert" className="space-y-2 p-4 text-sm text-[var(--secondary)]" data-testid="openui-error">
        <p className="font-semibold text-[var(--ink)]">交互内容无法显示</p>
        <p>{snapshot.message}</p>
      </div>
    )
  }

  const { artifact, interactive } = snapshot
  // 降级（未知组件/忽略属性）与丢弃（属性非法）都要说明，否则用户只会看到“少了一块”。
  const notable = snapshot.diagnostics

  function submit(componentId: string, answer: OpenUIAnswer) {
    runtime.dispatch({ type: 'submit-answer', componentId, answer })
  }

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="openui-view">
      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[var(--ink)]">
            {artifact.title ?? '交互内容'}
          </p>
          <p className="text-xs text-[var(--secondary)]" data-testid="openui-meta">
            生成教学内容 · 修订 {artifact.revision} · catalog v{artifact.catalogVersion}
            {artifact.ephemeral ? ' · 临时' : ''}
          </p>
        </div>
        <SourceSummary sources={artifact.sources} />
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-auto p-3">
        {snapshot.submitError ? (
          <p role="alert" className="rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2 text-sm text-[var(--secondary)]">
            {snapshot.submitError}
          </p>
        ) : null}

        {artifact.document.nodes.map((node) => (
          <OpenUIBlock
            key={node.id}
            node={node}
            state={interactive}
            handlers={{
              local: (action) => runtime.dispatch(action),
              submit,
            }}
          />
        ))}

        {notable.length > 0 ? (
          <details className="rounded-xl border border-dashed border-[var(--border)] p-2 text-xs text-[var(--secondary)]">
            <summary className="cursor-pointer">{notable.length} 处内容已降级或忽略</summary>
            <ul className="mt-1 list-disc space-y-1 pl-4">
              {notable.map((diagnostic, index) => (
                <li key={index}>{diagnostic.message}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </div>
  )
}

function IncompatibleContent({
  snapshot,
}: {
  snapshot: Extract<OpenUISnapshot, { status: 'incompatible' }>
}) {
  return (
    <div className="space-y-2 p-4" data-testid="openui-incompatible">
      <p role="status" className="text-sm font-semibold text-[var(--ink)]">
        {snapshot.title ?? '这份交互内容无法渲染'}
      </p>
      <p className="text-sm text-[var(--secondary)]">{snapshot.message}</p>
      <p className="text-xs text-[var(--secondary)]">下面是原始内容，仅供阅读；交互已关闭。</p>
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-[var(--surface-soft)] p-2 font-mono text-xs text-[var(--secondary)]">
        {snapshot.raw}
      </pre>
    </div>
  )
}

function SourceSummary({ sources }: { sources: ContentRef[] }) {
  if (sources.length === 0) {
    return (
      <span className="shrink-0 rounded-lg bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]">
        无可核实来源
      </span>
    )
  }

  return (
    <ul aria-label="内容来源" className="flex min-w-0 flex-wrap gap-1">
      {sources.map((source) => (
        <li
          key={`${source.kind}-${defaultResourceName(source)}`}
          className="max-w-full truncate rounded-lg bg-[var(--surface-soft)] px-2 py-1 text-xs text-[var(--secondary)]"
        >
          {contentKindLabel(source.kind)} · {defaultResourceName(source)}
        </li>
      ))}
    </ul>
  )
}
