/**
 * 顶栏的释放状态徽标（#216 S4）：可点击，展开只读的释放进度明细。
 *
 * 边界：
 * - 数据只来自 B0 只读投影（`lib/clients/release.ts` + `lib/study-thread/release-badge.ts`），
 *   组件不 fetch、不重算连续通过次数、不改后端释放状态机；
 * - 「状态词」与「条件行」的唯一所有者是 `release-badge.ts`，这里只决定排版与开合；
 * - 开合是纯展示状态：点外面或按 Esc 关闭，不写任何持久化。
 */
import { useEffect, useRef, useState } from 'react'
import { ChevronDown, ShieldCheck } from 'lucide-react'

import { Icon } from '@/components/ui/icon'
import { useStudyThreadEntryExtras } from '@/lib/study-thread/entry-extras-context'
import {
  releaseConditionRows,
  releaseBadgeText,
  useUnitRelease,
  type UnitReleaseRead,
} from '@/lib/study-thread/release-badge'

const TONE: Record<UnitReleaseRead['status'], string> = {
  unbound: 'text-[var(--muted)]',
  loading: 'text-[var(--muted)]',
  ready: 'text-[var(--secondary)]',
  error: 'text-[var(--error-text)]',
}

export function ReleaseBadge({ learningUnitId }: { learningUnitId: string | null }) {
  const { extras, pending } = useStudyThreadEntryExtras()
  const seededRelease =
    extras?.release && extras.release.learningUnitId === learningUnitId
      ? extras.release
      : null
  // The release is carried by the auxiliary read, which starts once the first
  // screen exists (#1226). Waiting for it is what keeps the badge from reading
  // the same chapter a second time.
  const read = useUnitRelease(pending && !extras ? null : learningUnitId, seededRelease)
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement | null>(null)
  const text = releaseBadgeText(read)

  useEffect(() => {
    if (!open) return
    function onPointerDown(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  // 没有绑定学习单元：没有单元就没有释放条件，不显示「未开始」这种假状态。
  if (!text) return null

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        type="button"
        data-testid="release-badge"
        data-release-status={read.status}
        aria-expanded={open}
        aria-controls="release-badge-detail"
        title="查看释放进度明细"
        onClick={() => setOpen((prev) => !prev)}
        className={`inline-flex min-h-8 items-center gap-1 whitespace-nowrap rounded-full bg-[var(--surface-soft)] px-2 py-1 text-xs ${TONE[read.status]} focus-visible:outline-2 focus-visible:outline-[var(--ring)]`}
      >
        <Icon icon={ShieldCheck} className="h-4 w-4" />
        <span>{text}</span>
        <Icon icon={ChevronDown} className="h-4 w-4" />
      </button>

      {open && (
        <div
          id="release-badge-detail"
          role="group"
          aria-label="释放进度明细"
          data-testid="release-badge-detail"
          className="absolute right-0 z-20 mt-1 w-64 space-y-2 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-xs shadow-lg"
        >
          {read.status === 'ready' ? (
            <>
              <p className="text-[var(--secondary)]">
                释放条件由后端只读判定，这里显示的是同一次投影。
              </p>
              <ul className="space-y-1">
                {releaseConditionRows(read.release).map((row) => (
                  <li
                    key={row.id}
                    className="flex items-center justify-between gap-2"
                    data-condition={row.id}
                    data-met={row.met ? 'true' : 'false'}
                  >
                    <span className="text-[var(--secondary)]">{row.label}</span>
                    <span
                      className={
                        row.met ? 'tabular-nums text-[var(--ink)]' : 'tabular-nums text-[var(--secondary)]'
                      }
                    >
                      {row.value}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : read.status === 'error' ? (
            <p role="status" className="text-[var(--error-text)]">
              {read.message}
            </p>
          ) : (
            <p role="status" className="text-[var(--secondary)]">
              正在读取释放进度…
            </p>
          )}
        </div>
      )}
    </div>
  )
}
