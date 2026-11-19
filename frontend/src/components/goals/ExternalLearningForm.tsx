import { useRef, useState } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { SURFACE_SECTION } from '@/components/ui/surface'
import {
  parseExternalReport,
  recordExternalReport,
  type ExternalReportParse,
  type ExternalReportWrite,
} from '@/lib/clients/goals'

/**
 * Manual external-learning record with a deterministic parse preview.
 *
 * The form shows what the parser found before saving, then saves through the one
 * write path (`activity_service.record_external_learning`). The saved record is
 * always labelled `user_report` / `not_verified`; the accuracy the learner
 * reports is echoed as a claim, never as mastery.
 */
export function ExternalLearningForm({
  onSaved,
}: {
  onSaved?: (write: ExternalReportWrite) => void
}) {
  const [rawText, setRawText] = useState('')
  const [activityId, setActivityId] = useState('')
  const [durationMinutes, setDurationMinutes] = useState('')
  const [parse, setParse] = useState<ExternalReportParse | null>(null)
  const [saved, setSaved] = useState<ExternalReportWrite | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const dedupeKey = useRef(crypto.randomUUID())

  async function preview() {
    if (!rawText.trim()) return
    setBusy(true)
    setError('')
    try {
      setParse(await parseExternalReport({ rawText: rawText.trim() }))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '解析失败')
    } finally {
      setBusy(false)
    }
  }

  async function save() {
    if (!rawText.trim()) return
    setBusy(true)
    setError('')
    try {
      const write = await recordExternalReport({
        rawText: rawText.trim(),
        dedupeKey: dedupeKey.current,
        activityId: activityId.trim() ? activityId.trim() : null,
        durationMinutes: durationMinutes.trim() ? Number(durationMinutes) : null,
      })
      dedupeKey.current = crypto.randomUUID()
      setSaved(write)
      setRawText('')
      setDurationMinutes('')
      onSaved?.(write)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-labelledby="external-learning-heading"
      className={`${SURFACE_SECTION} space-y-2 p-4`}
      data-parse-status={parse ? 'present' : busy ? 'pending' : 'none'}
      data-parse-accuracy={parse ? (parse.accuracyPercent === null ? 'unknown' : String(parse.accuracyPercent)) : 'none'}
      data-parse-duration={parse ? (parse.durationMinutes === null ? 'unknown' : String(parse.durationMinutes)) : 'none'}
      data-parse-source={parse ? parse.sourceType : 'none'}
      data-parse-verification={parse ? parse.verification : 'none'}
      data-report-status={saved ? saved.status : error ? 'error' : 'none'}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="external-learning-heading" className="font-semibold">
          记录软件外学习
        </h3>
        <Badge variant="outline">自报 · 未验证</Badge>
      </div>
      <p className="text-sm text-[var(--secondary)]">
        保留原话；日期、时长、主题由确定性规则解析，未知项保持为空。自报不会变成掌握率。
      </p>

      <label className="block space-y-1 text-sm">
        <span>原话</span>
        <textarea
          aria-label="外部学习原话"
          className="min-h-20 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-sm"
          placeholder="例：昨天两套听力各约 65%，练了 30 分钟"
          value={rawText}
          onChange={(event) => setRawText(event.target.value)}
        />
      </label>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-1 text-sm">
          <span>关联活动 ID（可选）</span>
          <Input
            aria-label="关联活动 ID"
            value={activityId}
            onChange={(event) => setActivityId(event.target.value)}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span>手动时长（分钟，可选）</span>
          <Input
            aria-label="手动时长（分钟）"
            inputMode="numeric"
            value={durationMinutes}
            onChange={(event) => setDurationMinutes(event.target.value)}
          />
        </label>
      </div>

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="secondary" disabled={busy || !rawText.trim()} onClick={() => void preview()}>
          解析预览
        </Button>
        <Button variant="primary" type="button" disabled={busy || !rawText.trim()} onClick={() => void save()}>
          保存记录
        </Button>
      </div>

      {error ? <p role="alert">{error}</p> : null}

      {parse ? (
        <dl className="space-y-1 text-sm" aria-label="解析结果" data-parse-table-status="present">
          <div className="flex gap-1">
            <dt>日期</dt>
            <dd>{parse.occurredOn ?? '未识别'}</dd>
          </div>
          <div className="flex gap-1">
            <dt>时长</dt>
            <dd>{parse.durationMinutes === null ? '未识别' : `${parse.durationMinutes} 分钟`}</dd>
          </div>
          <div className="flex gap-1">
            <dt>主题</dt>
            <dd>{parse.topics.length > 0 ? parse.topics.join('、') : '未识别'}</dd>
          </div>
          <div className="flex gap-1">
            <dt>自报百分比</dt>
            <dd>{parse.reportedPercentages.length > 0 ? `${parse.reportedPercentages.join('%、')}%` : '未提供'}</dd>
          </div>
          {parse.ambiguities.length > 0 ? (
            <div className="flex gap-1">
              <dt>不明确</dt>
              <dd>{parse.ambiguities.join('、')}</dd>
            </div>
          ) : null}
        </dl>
      ) : null}

      {saved ? (
        <p className="text-sm" role="status">
          已保存（{saved.status === 'already_applied' ? '重复提交，返回原记录' : '新增'}）：
          {saved.record.rawText} · {saved.record.sourceType} · {saved.record.verification}
        </p>
      ) : null}
    </section>
  )
}
