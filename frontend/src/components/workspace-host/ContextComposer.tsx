/**
 * 上下文面板：`@分区` 选择 → 冻结信封 → 发送 → 按原目标校验响应。
 *
 * 关键规则（W0 契约 §1.2 / 计划 §6.3）：
 * 1. 发送前把 target 冻结，响应处理期间**不读当前焦点**；
 * 2. 响应返回后只在原目标仍成立时写回；原标签关闭或换内容时不写任何分区，
 *    只给出“可打开的结果”，由用户显式打开；
 * 3. 发送动作本身由外部注入（W2 的 `createRun` 或测试里的 FakeRuntime），
 *    本组件不 import agent client，也不产生第二套请求路径。
 */

import { useState } from 'react'

import { ContextTargetPicker } from './ContextTargetPicker'
import { contentKindLabel } from '@/lib/workspace/content-ref'
import {
  createContextEnvelopeForView,
  defaultResourceName,
  listViewSelections,
  resolveContextResponse,
  type ContextEnvelope,
  type ContextResponseResolution,
} from '@/lib/workspace/context-envelope'
import { useWorkspaceState, workspaceStore, type WorkspaceStore } from '@/lib/workspace/workspace-store'
import { workspaceAdapterIndex, type AdapterIndex } from '@/lib/workspace/view-adapter'

type ApplyResolution = Extract<ContextResponseResolution, { status: 'apply' }>
type ReopenResolution = Extract<ContextResponseResolution, { status: 'reopen' }>

type ComposerStatus =
  | { kind: 'idle' }
  | { kind: 'sending' }
  | { kind: 'applied'; resolution: ApplyResolution }
  | { kind: 'reopen'; resolution: ReopenResolution; opened: boolean }
  | { kind: 'no-target' }
  | { kind: 'error'; message: string }

export interface ContextComposerProps {
  store?: WorkspaceStore
  adapterIndex?: AdapterIndex
  workspaceId?: string
  conversationId: string
  /** 发送动作：由 W2 的真实客户端或测试替身提供；只接收已冻结的信封。 */
  dispatch: (envelope: ContextEnvelope) => Promise<unknown>
}

export function ContextComposer({
  store = workspaceStore,
  adapterIndex = workspaceAdapterIndex,
  workspaceId = 'workspace_local',
  conversationId,
  dispatch,
}: ContextComposerProps) {
  const state = useWorkspaceState(store)
  const selections = listViewSelections(state.layout, { focusedPaneId: state.focusedPaneId })
  const [pickedViewKey, setPickedViewKey] = useState<string | null>(null)
  const [status, setStatus] = useState<ComposerStatus>({ kind: 'idle' })

  // 选择是派生的：选中的视图被关掉时回到当前分区，但**已发送**的信封不受影响。
  const selected =
    selections.find((selection) => selection.viewKey === pickedViewKey) ??
    selections.find((selection) => selection.isFocused) ??
    selections[0] ??
    null

  async function submit() {
    if (!selected || status.kind === 'sending') return

    const envelope = createContextEnvelopeForView({
      workspaceId,
      conversationId,
      view: {
        paneId: selected.paneId,
        tabId: selected.tabId,
        resource: selected.resource,
      },
      adapter: adapterIndex.get(selected.viewKey),
    })

    setStatus({ kind: 'sending' })
    try {
      await dispatch(envelope)
    } catch (error) {
      setStatus({
        kind: 'error',
        message: error instanceof Error && error.message ? error.message : '请求失败，请稍后重试',
      })
      return
    }

    // 校验用的是冻结目标 + 当前布局，不重读“当前焦点”。
    const resolution = resolveContextResponse(envelope, store.getSnapshot().layout)
    if (resolution.status === 'no-target') {
      setStatus({ kind: 'no-target' })
      return
    }
    if (resolution.status === 'apply') {
      setStatus({ kind: 'applied', resolution })
      return
    }
    setStatus({ kind: 'reopen', resolution, opened: false })
  }

  function openResult(resolution: ReopenResolution) {
    store.openTab(resolution.openable)
    setStatus({ kind: 'reopen', resolution, opened: true })
  }

  return (
    <section
      aria-label="上下文"
      data-testid="context-composer"
      className="flex w-full flex-col gap-3 rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] p-3"
    >
      <header className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-[var(--ink)]">上下文</h2>
        <p className="truncate text-xs text-[var(--secondary)]">引用哪个分区由你决定</p>
      </header>

      <ContextTargetPicker
        selections={selections}
        selectedViewKey={selected?.viewKey ?? null}
        onSelect={setPickedViewKey}
      />

      {selected ? (
        <p className="min-w-0 break-words text-xs text-[var(--secondary)]" data-testid="context-mention">
          {selected.mention}
          <span className="ml-2 font-mono">{selected.viewKey}</span>
        </p>
      ) : null}

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!selected || status.kind === 'sending'}
          className="rounded-xl bg-[var(--primary)] px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          {status.kind === 'sending' ? '正在发送…' : '发送'}
        </button>
        <p role="status" aria-live="polite" data-testid="context-status" className="min-w-0 text-xs text-[var(--secondary)]">
          {statusText(status)}
        </p>
      </div>

      {status.kind === 'reopen' ? (
        <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2">
          <p className="text-xs text-[var(--secondary)]" data-testid="context-openable">
            结果属于 {describeOpenable(status.resolution)}，不会写入其它分区。
          </p>
          <button
            type="button"
            data-testid="context-open-result"
            disabled={status.opened}
            onClick={() => openResult(status.resolution)}
            className="rounded-lg border border-[var(--border)] px-2 py-1 text-xs font-medium text-[var(--ink)] disabled:opacity-50"
          >
            {status.opened ? '已在新标签打开' : '在新标签打开结果'}
          </button>
        </div>
      ) : null}
    </section>
  )
}

function statusText(status: ComposerStatus): string {
  switch (status.kind) {
    case 'idle':
      return '选择分区后发送。'
    case 'sending':
      return '已冻结本次目标，等待响应。'
    case 'applied':
      return status.resolution.relocated
        ? '原标签被移动到别的分区，结果已写回同一个标签。'
        : '结果已写回原分区。'
    case 'reopen':
      return '原标签已关闭或内容已更换，结果没有写入任何分区。'
    case 'no-target':
      return '这次请求没有目标分区。'
    case 'error':
      return status.message
  }
}

function describeOpenable(resolution: ReopenResolution): string {
  const { openable, target } = resolution
  return `${contentKindLabel(openable.kind)} · ${defaultResourceName(openable)}（原分区 ${target.paneId} / ${target.tabId}）`
}
