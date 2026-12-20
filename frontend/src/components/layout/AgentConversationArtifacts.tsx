import { useId, useState } from 'react'
import { ChevronRight } from 'lucide-react'

import { ThreadOpenUICard } from '@/components/study-thread/ThreadOpenUICard'
import { Button } from '@/components/ui/button'
import { Collapse } from '@/components/ui/collapse'
import { Icon } from '@/components/ui/icon'
import {
  formatArtifactMeta,
  formatArtifactTitle,
  type AgentConversationArtifact,
} from '@/lib/agent/conversation-artifacts'

function rendersAsOpenUI(artifact: AgentConversationArtifact): boolean {
  if (artifact.rendererKind) return artifact.rendererKind === 'openui'
  if (artifact.artifactKind) return artifact.artifactKind === 'openui'
  return true
}

function AgentConversationArtifactCard({
  artifact,
  index,
  threadId,
  threadRevision,
  onRefreshThread,
  onOpenArtifact,
}: {
  artifact: AgentConversationArtifact
  index: number
  threadId?: string | null
  threadRevision?: number | null
  onRefreshThread?: (() => Promise<void> | void) | null
  onOpenArtifact: (artifactId: string) => void
}) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const label = formatArtifactTitle(index + 1, artifact.title)
  const meta = formatArtifactMeta(artifact)
  return (
    <article
      data-testid={`agent-conversation-artifact-${index + 1}`}
      data-artifact-id={artifact.artifactId}
      data-expanded={open ? 'true' : 'false'}
      className="overflow-hidden rounded-card border border-[var(--border)] bg-[var(--surface)]"
    >
      <div className="flex items-start gap-1 p-1">
        <Button
          type="button"
          variant="ghost"
          className="h-auto min-h-8 min-w-0 flex-1 justify-start gap-2 px-2 py-1 text-left text-xs font-medium text-[var(--ink)]"
          data-testid={`agent-conversation-artifact-toggle-${index + 1}`}
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((value) => !value)}
        >
          <Icon
            icon={ChevronRight}
            className={[
              'size-4 shrink-0 text-[var(--secondary)] transition-transform duration-[var(--duration-micro)] ease-[var(--ease-desktop)]',
              open ? 'rotate-90' : '',
            ]
              .filter(Boolean)
              .join(' ')}
            iconClassName="size-4"
          />
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="min-w-0 truncate">{label}</span>
            {meta ? (
              <span className="min-w-0 truncate text-xs font-normal text-[var(--muted)]">
                {meta}
              </span>
            ) : null}
          </span>
          <span className="ml-auto shrink-0 text-[var(--secondary)]">{open ? '收起预览' : '展开预览'}</span>
        </Button>
        <Button
          type="button"
          variant="secondary"
          className="h-8 min-h-0 shrink-0 px-2 text-xs"
          data-testid={`agent-conversation-artifact-open-${index + 1}`}
          onClick={() => onOpenArtifact(artifact.artifactId)}
        >
          打开副栏
        </Button>
      </div>
      <Collapse id={panelId} open={open}>
        {open ? (
          <div
            data-testid={`agent-conversation-artifact-body-${index + 1}`}
            className="border-t border-[var(--border-soft)]"
          >
            {rendersAsOpenUI(artifact) ? (
              <ThreadOpenUICard
                artifactId={artifact.artifactId}
                threadId={threadId ?? undefined}
                threadRevision={threadRevision ?? undefined}
                onRefreshThread={onRefreshThread ?? undefined}
              />
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 p-3 text-xs text-[var(--secondary)]">
                <span>这张讲解卡请在中央工作区查看。</span>
                <Button
                  type="button"
                  variant="secondary"
                  className="h-8 min-h-0 px-3 text-xs"
                  onClick={() => onOpenArtifact(artifact.artifactId)}
                >
                  在中央查看
                </Button>
              </div>
            )}
          </div>
        ) : null}
      </Collapse>
    </article>
  )
}

/**
 * 教练在当前对话里带来的卡：直接出现在对话流里，默认收起，一键展开后就是既有
 * 的可操作 OpenUI 卡（复用 `ThreadOpenUICard`，不另造渲染器）。
 */
export function AgentConversationArtifacts({
  artifacts,
  threadId,
  threadRevision,
  onRefreshThread,
  onOpenArtifact,
}: {
  artifacts: readonly AgentConversationArtifact[]
  threadId?: string | null
  threadRevision?: number | null
  onRefreshThread?: (() => Promise<void> | void) | null
  onOpenArtifact: (artifactId: string) => void
}) {
  if (artifacts.length === 0) return null
  return (
    <section
      aria-label="教练带来的卡"
      data-testid="agent-conversation-artifacts"
      className="space-y-2"
    >
      <p className="flex items-center justify-between gap-2 text-xs text-[var(--secondary)]">
        <span>教练带来的卡</span>
        <span data-testid="agent-conversation-artifact-count">共 {artifacts.length} 张</span>
      </p>
      <ul className="space-y-2">
        {artifacts.map((artifact, index) => (
          <li key={artifact.artifactId}>
            <AgentConversationArtifactCard
              artifact={artifact}
              index={index}
              threadId={threadId}
              threadRevision={threadRevision}
              onRefreshThread={onRefreshThread}
              onOpenArtifact={onOpenArtifact}
            />
          </li>
        ))}
      </ul>
    </section>
  )
}
