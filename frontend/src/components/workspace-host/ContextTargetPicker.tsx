/**
 * `@分区` 选择器。
 *
 * 显示人类可读名（`@阅读 · unit_1`），同时把稳定 ID（`paneId::tabId`）放在
 * `data-view-key` 上：用户看到的名字可以变，引用不会因此指向别处。
 */

import type { KeyboardEvent } from 'react'

import type { ViewSelection } from '@/lib/workspace/context-envelope'

export interface ContextTargetPickerProps {
  selections: ViewSelection[]
  selectedViewKey: string | null
  onSelect: (viewKey: string) => void
  label?: string
}

export function ContextTargetPicker({
  selections,
  selectedViewKey,
  onSelect,
  label = '@ 分区',
}: ContextTargetPickerProps) {
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    if (selections.length === 0) return
    event.preventDefault()

    const current = selections.findIndex((selection) => selection.viewKey === selectedViewKey)
    const delta = event.key === 'ArrowDown' ? 1 : -1
    const next = selections[(current + delta + selections.length) % selections.length]
    if (!next) return
    onSelect(next.viewKey)

    const option = event.currentTarget.querySelector<HTMLElement>(
      `[data-view-key="${next.viewKey}"]`,
    )
    option?.focus()
  }

  return (
    <div className="space-y-2">
      <p className="text-xs font-medium text-[var(--secondary)]" id="context-picker-label">
        {label}
      </p>

      {selections.length === 0 ? (
        <p role="status" className="text-sm text-[var(--secondary)]" data-testid="context-empty">
          还没有可引用的分区内容。
        </p>
      ) : (
        <div
          role="listbox"
          aria-labelledby="context-picker-label"
          data-testid="context-picker"
          className="flex flex-col gap-1"
          onKeyDown={onKeyDown}
        >
          {selections.map((selection) => {
            const selected = selection.viewKey === selectedViewKey
            return (
              <button
                key={selection.viewKey}
                type="button"
                role="option"
                aria-selected={selected}
                tabIndex={selected ? 0 : -1}
                data-view-key={selection.viewKey}
                data-testid={`context-option-${selection.viewKey}`}
                onClick={() => onSelect(selection.viewKey)}
                className={
                  selected
                    ? 'flex flex-wrap items-center gap-2 rounded-lg bg-[var(--accent)] px-2 py-1.5 text-left text-sm font-semibold text-[var(--primary)]'
                    : 'flex flex-wrap items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm text-[var(--secondary)] hover:bg-[var(--state-hover)]'
                }
              >
                <span className="min-w-0 break-words">{selection.mention}</span>
                <span className="font-mono text-xs text-[var(--secondary)]">
                  {selection.viewKey}
                </span>
                {selection.isFocused ? (
                  <span className="rounded-md bg-[var(--panel-bg)] px-1.5 py-0.5 text-xs text-[var(--secondary)]">
                    当前分区
                  </span>
                ) : null}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
