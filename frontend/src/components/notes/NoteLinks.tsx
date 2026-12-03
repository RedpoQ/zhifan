/**
 * 笔记链接面板（W4-04）：出链、反链与未解析/重名/断链提示。
 *
 * 边界：
 * - 链接在保存时解析成**稳定 targetNoteId**，所以改名/移动后仍然有效；本组件只读，
 *   不写链接——解析只发生在保存事务里（`note_service._sync_note_links`）；
 * - 重名**只给候选**：不自动选第一条，也不提供“连到第一个”的按钮（A17）。用户点候选
 *   只是打开那篇笔记去确认；改写链接必须回到正文；
 * - 未解析保持未解析：这里不会创建笔记，也不会把标签文本猜成某篇笔记；
 * - 目标已删除时显示断链提示，**不提供跳转**（打开一篇已删除笔记只会得到 404 占位）；
 * - 数据只经 `lib/clients/notes.ts`；组件不碰 `fetch`，不挂路由，也不改工作区。
 */

import { useCallback, useEffect, useState } from 'react'

import {
  listNoteBacklinks,
  listNoteLinks,
  type NoteBacklink,
  type NoteLink,
  type NoteLinkStatus,
} from '@/lib/clients/notes'

export type NoteLinksProps = {
  noteId: string
  /** 宿主在正文保存或手动重读时递增，促使链接面板同步刷新。 */
  refreshKey?: string | number
  /** 打开某篇笔记（revision 可选）。宿主负责把它放进中央视图。 */
  onOpen?: (noteId: string, revision?: number) => void
}

type LoadSnapshot =
  | { key: string; status: 'ready'; links: NoteLink[]; backlinks: NoteBacklink[] }
  | { key: string; status: 'error'; message: string }

type LoadView =
  | { status: 'loading' }
  | { status: 'ready'; links: NoteLink[]; backlinks: NoteBacklink[] }
  | { status: 'error'; message: string }

const STATUS_LABELS: Record<NoteLinkStatus, string> = {
  resolved: '已解析',
  unresolved: '未解析',
  ambiguous: '名称重复',
  deleted: '目标已删除',
}

const STATUS_STYLES: Record<NoteLinkStatus, string> = {
  resolved: 'bg-[var(--accent)] text-[var(--primary)]',
  unresolved: 'bg-[var(--surface-soft)] text-[var(--secondary)]',
  ambiguous: 'bg-[var(--warning-bg)] text-[var(--warning-text)]',
  deleted: 'bg-[var(--error-bg)] text-[var(--error-text)]',
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return '链接读取失败，请稍后重试。'
}

export function NoteLinks({ noteId, refreshKey, onOpen }: NoteLinksProps) {
  const [snapshot, setSnapshot] = useState<LoadSnapshot | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const requestKey = `${noteId}|${refreshKey ?? ''}|${reloadToken}`

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const [links, backlinks] = await Promise.all([
          listNoteLinks(noteId),
          listNoteBacklinks(noteId),
        ])
        if (cancelled) return
        if (!Array.isArray(links?.items) || !Array.isArray(backlinks?.items)) {
          throw new Error('链接数据格式无效，请重试。')
        }
        setSnapshot({
          key: requestKey,
          status: 'ready',
          links: links.items,
          backlinks: backlinks.items,
        })
      } catch (error) {
        if (cancelled) return
        setSnapshot({ key: requestKey, status: 'error', message: messageOf(error) })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [noteId, requestKey])

  const retry = useCallback(() => {
    setReloadToken((token) => token + 1)
  }, [])

  const load: LoadView = !snapshot || snapshot.key !== requestKey
    ? { status: 'loading' }
    : snapshot

  if (load.status === 'loading') {
    return (
      <p role="status" data-testid="note-links-loading" className="px-4 py-3 text-xs text-[var(--secondary)]">
        正在读取链接…
      </p>
    )
  }

  if (load.status === 'error') {
    return (
      <div
        role="alert"
        data-testid="note-links-error"
        className="flex flex-wrap items-center gap-3 border-b border-[var(--border)] bg-[var(--surface-soft)] px-4 py-2 text-xs text-[var(--secondary)]"
      >
        <span>{load.message}</span>
        <button
          type="button"
          onClick={retry}
          className="rounded-lg border border-[var(--border)] px-2 py-1 font-semibold"
        >
          重试
        </button>
      </div>
    )
  }

  const { links, backlinks } = load

  return (
    <section
      data-testid="note-links"
      data-note-id={noteId}
      className="flex max-h-48 shrink-0 flex-col gap-3 overflow-auto border-b border-[var(--border)] px-4 py-3 text-xs text-[var(--secondary)]"
    >
      <div>
        <p className="mb-1 font-semibold text-[var(--ink)]">出链</p>
        {links.length === 0 ? (
          <p data-testid="note-links-empty">正文里还没有 [[链接]]。</p>
        ) : (
          <ul data-testid="note-links-list" className="flex flex-col gap-1">
            {links.map((link) => {
              // 未解析/重名都可能已经有同名笔记：候选来自读取时的实时查询，
              // 所以两种状态都要显示，而不是只在 ambiguous 时显示。
              const showsCandidates =
                (link.status === 'ambiguous' || link.status === 'unresolved') &&
                link.candidates.length > 0
              return (
                <li
                  key={link.label}
                  data-testid={`note-link-${link.label}`}
                  data-status={link.status}
                  className="flex flex-wrap items-center gap-2"
                >
                  {link.status === 'resolved' && link.targetNoteId ? (
                    <button
                      type="button"
                      data-testid={`note-link-open-${link.label}`}
                      onClick={() => onOpen?.(link.targetNoteId as string, link.targetRevision ?? undefined)}
                      className="font-semibold text-[var(--primary)] underline decoration-dotted"
                    >
                      {link.label}
                    </button>
                  ) : (
                    <span className="font-semibold text-[var(--ink)]">{link.label}</span>
                  )}
                  <span
                    data-testid={`note-link-status-${link.label}`}
                    className={`rounded-full px-2 py-0.5 text-xs ${STATUS_STYLES[link.status]}`}
                  >
                    {STATUS_LABELS[link.status]}
                  </span>
                  {link.hint ? (
                    <span data-testid={`note-link-hint-${link.label}`} className="text-xs">
                      {link.hint}
                    </span>
                  ) : null}
                  {showsCandidates ? (
                    <span className="flex flex-wrap items-center gap-1">
                      <span className="text-xs">
                        {link.status === 'ambiguous' ? '候选：' : '现在的同名笔记：'}
                      </span>
                      {link.candidates.map((candidate) => (
                        <button
                          key={candidate.id}
                          type="button"
                          data-testid={`note-link-candidate-${candidate.id}`}
                          onClick={() => onOpen?.(candidate.id)}
                          className="rounded-lg border border-[var(--border)] px-2 py-0.5 text-xs"
                        >
                          {candidate.title} · {candidate.id.slice(-4)}
                        </button>
                      ))}
                    </span>
                  ) : null}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      <div>
        <p className="mb-1 font-semibold text-[var(--ink)]">反链</p>
        {backlinks.length === 0 ? (
          <p data-testid="note-backlinks-empty">还没有笔记链接到这里。</p>
        ) : (
          <ul data-testid="note-backlinks-list" className="flex flex-col gap-1">
            {backlinks.map((backlink) => (
              <li key={`${backlink.sourceNoteId}:${backlink.label}`}>
                <button
                  type="button"
                  data-testid={`note-backlink-${backlink.sourceNoteId}`}
                  onClick={() => onOpen?.(backlink.sourceNoteId, backlink.sourceRevision)}
                  className="text-[var(--primary)] underline decoration-dotted"
                >
                  {backlink.sourceTitle}
                </button>
                <span className="ml-2 text-xs">（[[{backlink.label}]]）</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <p className="text-xs">
        链接在保存时解析为稳定目标 id；改名或移动文件夹不会断开。未解析与重名都不会自动创建或自动连接。
      </p>
    </section>
  )
}
