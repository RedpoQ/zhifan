import { readingStatusLabel } from '@/lib/reading-status-labels'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowLeft,
  BrainCircuit,
  History,
  Cpu,
  ExternalLink,
} from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import type { ReadingResponse } from '@/lib/api-types'

type ReadingNavProps = {
  documentId?: string
  unitId?: string
  reading: ReadingResponse | null
  /** 阅读页自己的常驻主动作（「在此处学习」，#1185）；排在本行其他动作之前。 */
  primaryAction?: ReactNode
}

export function ReadingNav({ documentId, unitId, reading, primaryAction }: ReadingNavProps) {
  const statusBadge = () => {
    if (!reading) return null
    switch (reading.status) {
      case 'RESOLVED':
        return (
          <Badge variant="secondary" data-state="RESOLVED" className="gap-1 font-medium text-[var(--success-text)] bg-[var(--success-bg)] border-[var(--success-border)]">
            {readingStatusLabel(reading.status)}
          </Badge>
        )
      case 'PAGE_SCOPE':
        return (
          <Badge variant="outline" data-state="PAGE_SCOPE" className="gap-1 font-medium text-[var(--warning-text)] bg-[var(--warning-bg)] border-[var(--warning-border)]">
            {readingStatusLabel(reading.status)}
          </Badge>
        )
      case 'UNLOCATABLE':
        return (
          <Badge variant="destructive" data-state="UNLOCATABLE" className="gap-1 font-medium">
            {readingStatusLabel(reading.status)}
          </Badge>
        )
      default:
        return null
    }
  }

  return (
    <header className="min-w-0 space-y-4">
      {/* Primary action & contextual navigation bar */}
      <nav aria-label="阅读上下文导航" className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div className="flex flex-wrap items-center gap-2">
          {documentId && (
            <Button variant="ghost" asChild className="gap-1.5 text-muted-foreground hover:text-foreground">
              <Link to={`/analysis/${documentId}`}>
                <ArrowLeft className="h-4 w-4" />
                返回学习地图
              </Link>
            </Button>
          )}
          {documentId && (
            <Button variant="ghost" asChild className="gap-1.5 text-muted-foreground hover:text-foreground">
              <Link to={`/study/${documentId}`} state={{ unitId }}>
                <ExternalLink className="h-4 w-4" />
                旧版训练（兼容入口）
              </Link>
            </Button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {primaryAction}
          {documentId && (
            <Button variant="ghost" asChild className="gap-1.5">
              <Link to={`/history/${documentId}`}>
                <History className="h-4 w-4" />
                资料学习历史
              </Link>
            </Button>
          )}
          {/* 主线是 AI 学习任务；「先自己复述」是同一页上的确定性能力，不是并列模式。 */}
          {documentId && unitId && (
            <Button variant="secondary" asChild className="gap-1.5">
              <Link to={`/recall/${documentId}/${unitId}`}>
                <BrainCircuit className="h-4 w-4" />
                先自己复述一遍
              </Link>
            </Button>
          )}
          {documentId && unitId && (
            <Button variant="primary" asChild className="gap-1.5 font-medium shadow-sm">
              <Link to={`/recall/${documentId}/${unitId}?mode=ai`}>
                <Cpu className="h-4 w-4 text-[var(--primary)]" />
                AI 学习任务
              </Link>
            </Button>
          )}
        </div>
      </nav>

      {/* Document & Unit Headers */}
      <div className="min-w-0 space-y-1">
        <h1 className="break-words break-all [overflow-wrap:anywhere] text-2xl font-semibold tracking-tight text-foreground">
          {reading?.documentTitle ?? '资料阅读'}
        </h1>
        {reading && (
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <h2 className="break-words break-all [overflow-wrap:anywhere] text-xl font-semibold text-foreground">
              {reading.unitTitle}
            </h2>
            {statusBadge()}
          </div>
        )}
      </div>

      {/* Metadata and limitations */}
      {reading && (
        <div className="min-w-0 space-y-1.5">
          <p className="break-words break-all [overflow-wrap:anywhere] text-xs text-[var(--secondary)]">
            内容修订：{reading.contentRevisionId ?? '未知'} · {readingStatusLabel(reading.status)}
          </p>
          {reading.limitations.map((text) => (
            <p key={text} className="break-words break-all [overflow-wrap:anywhere] text-sm text-[var(--secondary)]">
              {text}
            </p>
          ))}
        </div>
      )}
    </header>
  )
}
