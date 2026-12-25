import { useRef, useState, type ClipboardEvent } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { SURFACE_SECTION } from '@/components/ui/surface'
import {
  createExternalLearningRecord,
  parseExternalReport,
  recordExternalReport,
  type ExternalLearningRecordWrite,
  type ExternalReportParse,
  type ExternalReportWrite,
} from '@/lib/clients/goals'
import {
  saveNoteWithExternalRecord,
  type SaveNoteWithExternalRecordResult,
} from '@/lib/clients/notes'
import { openContent } from '@/lib/workspace/open-content'

function normalizeLineEndings(text: string): string {
  return text.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
}

/** 「保存为笔记」创建的笔记标题；正文默认为空，不自动复制原文。 */
const NOTE_TITLE = '外部学习笔记'

/** 可选来源字段：留空即「未填写」，不向上送空字符串。 */
function optionalField(value: string): string | null {
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

/** 将 textarea（LF 归一化）上的光标偏移映射回保留 CRLF 的精确原文偏移。 */
function mapDisplayOffsetToExact(exact: string, displayOffset: number): number {
  let exactIdx = 0
  let displayIdx = 0
  while (exactIdx < exact.length && displayIdx < displayOffset) {
    if (exact[exactIdx] === '\r' && exact[exactIdx + 1] === '\n') {
      exactIdx += 2
    } else {
      exactIdx += 1
    }
    displayIdx += 1
  }
  return exactIdx
}

/** 仅把显示文本的公共前后缀之外的最小编辑差异应用到精确原文，保留未编辑区域的 CRLF。 */
function applyDisplayEditToExact(exact: string, nextDisplay: string): string {
  const prevDisplay = normalizeLineEndings(exact)
  if (prevDisplay === nextDisplay) return exact
  const minLen = Math.min(prevDisplay.length, nextDisplay.length)
  let prefixLen = 0
  while (prefixLen < minLen && prevDisplay[prefixLen] === nextDisplay[prefixLen]) {
    prefixLen += 1
  }
  let suffixLen = 0
  while (
    suffixLen < minLen - prefixLen &&
    prevDisplay[prevDisplay.length - 1 - suffixLen] === nextDisplay[nextDisplay.length - 1 - suffixLen]
  ) {
    suffixLen += 1
  }
  const exactStart = mapDisplayOffsetToExact(exact, prefixLen)
  const exactEnd = mapDisplayOffsetToExact(exact, prevDisplay.length - suffixLen)
  const inserted = nextDisplay.slice(prefixLen, nextDisplay.length - suffixLen)
  return `${exact.slice(0, exactStart)}${inserted}${exact.slice(exactEnd)}`
}

/**
 * 外部学习原文录入与解析表单。
 *
 * - `mode="record"`（默认用于正式无 Key 外部原文导入）：调用 `POST /api/external-learning-records`；
 * - `mode="report"`（兼容 Goals 指标页）：调用 `POST /api/external-learning-reports`；
 * - 通过 `onPaste` 从 `ClipboardEvent.clipboardData` 采集原文并保留首尾空白、Unicode 与 `\r\n`（CRLF）。
 */
export function ExternalLearningForm({
  onSaved,
  onOpenRecord,
  onNoteSaved,
  saveVariant = 'primary',
  mode = 'report',
}: {
  onSaved?: (write: ExternalLearningRecordWrite | ExternalReportWrite) => void
  onOpenRecord?: (recordId: string) => void
  onNoteSaved?: (write: SaveNoteWithExternalRecordResult) => void
  saveVariant?: 'primary' | 'secondary'
  mode?: 'report' | 'record'
}) {
  const [rawText, setRawText] = useState('')
  const exactRawTextRef = useRef('')
  const [hasCrlf, setHasCrlf] = useState(false)
  const [activityId, setActivityId] = useState('')
  const [durationMinutes, setDurationMinutes] = useState('')
  const [platform, setPlatform] = useState('')
  const [sourceUrl, setSourceUrl] = useState('')
  const [parse, setParse] = useState<ExternalReportParse | null>(null)
  const [saved, setSaved] = useState<ExternalLearningRecordWrite | ExternalReportWrite | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [savingNote, setSavingNote] = useState(false)
  const [noteError, setNoteError] = useState('')
  const [noteSaved, setNoteSaved] = useState<SaveNoteWithExternalRecordResult | null>(null)
  const dedupeKey = useRef(crypto.randomUUID())
  const noteKey = useRef(crypto.randomUUID())

  function handlePaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const pasted = event.clipboardData?.getData('text/plain')
    if (pasted === undefined) return
    event.preventDefault()
    const target = event.currentTarget
    const start = target.selectionStart ?? rawText.length
    const end = target.selectionEnd ?? rawText.length
    const exact = exactRawTextRef.current
    const exactStart = mapDisplayOffsetToExact(exact, start)
    const exactEnd = mapDisplayOffsetToExact(exact, end)
    const nextExact =
      exact.length === 0 || (start === 0 && end === rawText.length)
        ? pasted
        : `${exact.slice(0, exactStart)}${pasted}${exact.slice(exactEnd)}`
    exactRawTextRef.current = nextExact
    setHasCrlf(nextExact.includes('\r\n'))
    setRawText(normalizeLineEndings(nextExact))
    dedupeKey.current = crypto.randomUUID()
    noteKey.current = crypto.randomUUID()
  }

  function handleRawTextChange(nextDisplay: string) {
    const nextExact = applyDisplayEditToExact(exactRawTextRef.current, nextDisplay)
    exactRawTextRef.current = nextExact
    setHasCrlf(nextExact.includes('\r\n'))
    setRawText(nextDisplay)
    dedupeKey.current = crypto.randomUUID()
    noteKey.current = crypto.randomUUID()
  }

  function handleFieldChange(setter: (value: string) => void, value: string) {
    setter(value)
    dedupeKey.current = crypto.randomUUID()
    noteKey.current = crypto.randomUUID()
  }

  async function preview() {
    const payloadText = exactRawTextRef.current || rawText
    if (!payloadText.trim()) return
    setBusy(true)
    setError('')
    try {
      setParse(await parseExternalReport({ rawText: payloadText }))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '解析失败')
    } finally {
      setBusy(false)
    }
  }

  async function save() {
    const payloadText = exactRawTextRef.current || rawText
    if (!payloadText.trim()) return
    const submittedText = payloadText
    const submittedKey = dedupeKey.current
    const submittedPlatform = optionalField(platform)
    const submittedSourceUrl = optionalField(sourceUrl)
    setBusy(true)
    setError('')
    setNoteError('')
    try {
      const write =
        mode === 'record'
          ? await createExternalLearningRecord({
              rawText: submittedText,
              dedupeKey: submittedKey,
              platform: submittedPlatform,
              sourceUrl: submittedSourceUrl,
            })
          : await recordExternalReport({
              rawText: submittedText,
              dedupeKey: submittedKey,
              activityId: activityId.trim() ? activityId.trim() : null,
              durationMinutes: durationMinutes.trim() ? Number(durationMinutes) : null,
              platform: submittedPlatform,
              sourceUrl: submittedSourceUrl,
            })
      setSaved(write)
      setNoteSaved(null)
      // 仅当在途请求期间用户未修改任何输入时才清空；若已输入新内容则保留新内容与新键。
      // 任一字段的改动都会刷新 dedupeKey，所以它还等于提交时的键，就说明没有任何编辑。
      const currentExact = exactRawTextRef.current || rawText
      if (currentExact === submittedText && dedupeKey.current === submittedKey) {
        dedupeKey.current = crypto.randomUUID()
        exactRawTextRef.current = ''
        setHasCrlf(false)
        setRawText('')
        setDurationMinutes('')
        setPlatform('')
        setSourceUrl('')
      }
      onSaved?.(write)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  async function saveAsNote() {
    const payloadText = exactRawTextRef.current || rawText
    if (!payloadText.trim() || savingNote) return
    const submittedKey = noteKey.current
    setSavingNote(true)
    setNoteError('')
    try {
      const write = await saveNoteWithExternalRecord({
        rawText: payloadText,
        idempotencyKey: submittedKey,
        title: NOTE_TITLE,
        platform: optionalField(platform),
        sourceUrl: optionalField(sourceUrl),
      })
      setNoteSaved(write)
      setSaved(null)
      onNoteSaved?.(write)
    } catch (reason) {
      setNoteError(reason instanceof Error ? reason.message : '保存为笔记失败')
    } finally {
      setSavingNote(false)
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
          {mode === 'record' ? '粘贴保存外部学习原文' : '记录软件外学习'}
        </h3>
        <Badge variant="outline">本人自报 · 不算掌握证明</Badge>
      </div>
      <p className="text-sm text-[var(--secondary)]">
        {mode === 'record'
          ? '会原样保留你的记录内容（含换行与 Unicode）；来源与链接可留空，留空就显示为「未知」。两个保存动作都在本地写入，不需要模型。'
          : '会原样保留你的记录内容；日期、时长、主题会按固定规则自动提取，识别不到的会留空。这是你自己记录的内容，不算掌握证明。'}
      </p>

      <label className="block space-y-1 text-sm">
        <span>原话</span>
        <textarea
          aria-label="外部学习原话"
          data-testid="external-learning-raw-input"
          className="min-h-20 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-sm"
          placeholder="例：昨天两套听力各约 65%，练了 30 分钟"
          value={rawText}
          onPaste={handlePaste}
          onChange={(event) => handleRawTextChange(event.target.value)}
        />
      </label>
      {hasCrlf ? (
        <p className="text-xs text-[var(--secondary)]" data-testid="external-learning-crlf-preserved">
          已读取剪贴板原文，保存时将原样保留格式与换行。
        </p>
      ) : null}

      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-1 text-sm">
          <span>平台（可选）</span>
          <Input
            aria-label="平台"
            placeholder="例：B站 / Coursera"
            value={platform}
            onChange={(event) => handleFieldChange(setPlatform, event.target.value)}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span>原始链接（可选）</span>
          <Input
            aria-label="原始链接"
            inputMode="url"
            placeholder="https://…"
            value={sourceUrl}
            onChange={(event) => handleFieldChange(setSourceUrl, event.target.value)}
          />
        </label>
      </div>

      {mode === 'report' ? (
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <span>关联活动编号（可选）</span>
            <Input
              aria-label="关联活动编号"
              value={activityId}
              onChange={(event) => handleFieldChange(setActivityId, event.target.value)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>手动时长（分钟，可选）</span>
            <Input
              aria-label="手动时长（分钟）"
              inputMode="numeric"
              value={durationMinutes}
              onChange={(event) => handleFieldChange(setDurationMinutes, event.target.value)}
            />
          </label>
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {mode === 'report' ? (
          <Button type="button" variant="secondary" disabled={busy || !rawText.trim()} onClick={() => void preview()}>
            解析预览
          </Button>
        ) : null}
        <Button
          variant={saveVariant}
          type="button"
          data-testid="external-learning-save"
          disabled={busy || savingNote || !rawText.trim()}
          onClick={() => void save()}
        >
          {mode === 'record' ? '保存原文' : '保存记录'}
        </Button>
        {mode === 'record' ? (
          <Button
            type="button"
            variant="secondary"
            data-testid="external-learning-save-note"
            disabled={busy || savingNote || !rawText.trim()}
            onClick={() => void saveAsNote()}
          >
            {savingNote ? '正在保存原文与笔记…' : '保存为笔记'}
          </Button>
        ) : null}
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
        <div
          className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-sm"
          data-testid="external-learning-saved"
          data-record-id={saved.record.id}
        >
          <p
            role="status"
            data-source-type={saved.record.sourceType}
            data-verification={saved.record.verification}
            title={`Record ID: ${saved.record.id} · ${saved.record.sourceType} · ${saved.record.verification}`}
          >
            已保存（{saved.status === 'already_applied' ? '已保存过，保留原记录' : '新增'}）：
            {saved.record.rawText} ·{' '}
            {saved.record.sourceType === 'user_report' ? '本人自报' : saved.record.sourceType} ·{' '}
            {saved.record.verification === 'not_verified' ? '未核验（不算掌握证明）' : saved.record.verification}
          </p>
          <p className="font-mono text-xs text-[var(--muted)]" title={`Record ID: ${saved.record.id}`}>
            记录编号：{saved.record.id}
          </p>
          <p className="text-xs text-[var(--secondary)]" data-testid="external-saved-provenance">
            来源：{saved.record.platform ?? '未知'} · 链接：{saved.record.sourceUrl ?? '未知'}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              data-testid="external-saved-open-source"
              className="h-7 px-2 text-xs"
              onClick={() => {
                if (onOpenRecord) {
                  onOpenRecord(saved.record.id)
                } else {
                  openContent({ kind: 'external', id: saved.record.id })
                }
              }}
            >
              在工作区查看原文
            </Button>
          </div>
        </div>
      ) : null}

      {noteSaved ? (
        <div
          className="space-y-2 rounded-control border border-[var(--border)] bg-[var(--panel-bg)] p-3 text-sm"
          data-testid="external-capture-saved"
          data-record-id={noteSaved.record.id}
          data-note-id={noteSaved.note.id}
          data-capture-status={noteSaved.status}
        >
          <p role="status">
            已保存原文与笔记（{noteSaved.status === 'already_applied' ? '已保存过，保留原记录与笔记' : '新增'}）
            · 本人自报 · 未核验（不算掌握证明）
          </p>
          <p className="font-mono text-xs text-[var(--muted)]">记录编号：{noteSaved.record.id}</p>
          <p className="text-xs text-[var(--secondary)]" data-testid="external-capture-provenance">
            来源：{noteSaved.record.platform ?? '未知'} · 链接：{noteSaved.record.sourceUrl ?? '未知'}
          </p>
          <p className="text-xs text-[var(--secondary)]">
            笔记「{noteSaved.note.title}」revision {noteSaved.note.revision}：初始正文就是这段原文（换行与首尾空白原样保留），
            打开后可以继续编辑；它不会自动成为证据或掌握结论。
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              data-testid="external-capture-open-note"
              className="h-7 px-2 text-xs"
              onClick={() => openContent({
                kind: 'note',
                id: noteSaved.note.id,
                revision: noteSaved.note.revision,
              })}
            >
              打开笔记
            </Button>
            <Button
              type="button"
              variant="secondary"
              data-testid="external-capture-open-source"
              className="h-7 px-2 text-xs"
              onClick={() => {
                if (onOpenRecord) {
                  onOpenRecord(noteSaved.record.id)
                } else {
                  openContent({ kind: 'external', id: noteSaved.record.id })
                }
              }}
            >
              在工作区查看原文
            </Button>
          </div>
        </div>
      ) : null}

      {noteError ? (
        <div className="space-y-1 text-xs" data-testid="external-capture-error">
          <p role="alert" className="text-[var(--error-text)]">
            保存为笔记失败：{noteError}
          </p>
          <p className="text-[var(--secondary)]">
            原文与笔记都没有写入（不会出现只存了原文的中间状态）；原文仍在这里，重试会用同一个请求标识。
          </p>
        </div>
      ) : null}
    </section>
  )
}
