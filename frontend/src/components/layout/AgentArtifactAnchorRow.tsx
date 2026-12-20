import { Button } from '@/components/ui/button'
import { formatArtifactTitle } from '@/lib/agent/conversation-artifacts'
import { agentSession } from '@/lib/agent/session-store'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

export type ArtifactAnchorRowProps = {
  threadId: string
  artifactId: string
  /** 本对话里的序号（从 1 起）：没有标题时它就是这一行的全部标签。 */
  index: number
  title?: string
  meta?: string | null
  selected?: boolean
  testId: string
  className?: string
}

/**
 * 右栏的图解导航行：点击在副栏打开该图解，再次点击（或选中态点「关闭副栏」）关闭副栏。
 */
export function ArtifactAnchorRow({
  threadId,
  artifactId,
  index,
  title,
  meta,
  selected = false,
  testId,
  className,
}: ArtifactAnchorRowProps) {
  const label = formatArtifactTitle(index, title)
  const actionLabel = selected ? '关闭副栏' : '打开副栏'
  return (
    <Button
      type="button"
      variant={selected ? 'secondary' : 'ghost'}
      className={[
        'h-auto min-h-8 w-full justify-between gap-2 px-2 py-1.5 text-left text-xs',
        selected ? 'border border-[var(--brand-border)] font-medium text-[var(--ink)]' : '',
        className ?? '',
      ]
        .filter(Boolean)
        .join(' ')}
      data-testid={testId}
      data-artifact-id={artifactId}
      data-selected={selected ? 'true' : 'false'}
      aria-pressed={selected}
      aria-label={selected ? `关闭副栏${label}` : `在副栏打开${label}`}
      title={title ? `${title}${meta ? `（${meta}）` : ''} → ${actionLabel}` : actionLabel}
      onClick={() => {
        agentSession.markArtifactsViewed()
        if (selected) {
          threadWorkbenchBridge.setArtifactAnchor(threadId, null)
          return
        }
        threadWorkbenchBridge.openArtifact(threadId, artifactId)
      }}
    >
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="min-w-0 truncate">{label}</span>
        {meta ? (
          <span className="min-w-0 truncate text-xs font-normal text-[var(--muted)]">
            {meta}
          </span>
        ) : null}
      </span>
      <span className="shrink-0 text-[var(--muted)]">{actionLabel}</span>
    </Button>
  )
}
