import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { SUBSECTION_TITLE } from '@/components/ui/typography'
import {
  BackupApiError,
  createBackup,
  getBackup,
  listBackups,
  type BackupDetail,
  type BackupList,
  type BackupListEntry,
  type CreatedBackup,
} from '@/lib/clients/backups'

/**
 * 设置页「数据与备份」里的备份区：创建 / 列出 / 查看本机备份。
 *
 * 产品边界（用户 2026-11-15 拍板，`.logs/impl-backup/DECISION_TABLE.md` §2.1、§5 第 1 条）：
 * **接，但只接创建 / 列出 / 查看**。`POST /api/backups/{id}/restore` 在用户可见边界恒返回
 * `501 BACKUP_RESTORE_DISABLED`，所以这里既没有恢复控件，也不写「可以恢复」这类提示；
 * 同理不做导出。
 *
 * 四条行为约定（改动时一起看）：
 * - **不自动发请求**：挂载时不创建、也不读取备份；请求只由按钮触发（`useEffect` 里创建备份是禁止的）。
 * - **失败不是空态**：后端不可用或非 2xx 时给一条可读错误 + 「重试」，绝不显示「还没有备份」。
 * - **状态如实**：创建中禁用按钮并改文案，不做进度条假动画。
 * - **只展示非敏感事实**：时间、格式版本、文件数、总字节、校验结论、核对发现的问题；
 *   不回显任何凭据。绝对路径只用于让用户找到备份目录。
 *
 * 层级：`SettingsPage` 的 `settings-data` 分区（h2）→ 本卡 `SURFACE_SECTION`（h3）→ 块内次级结果用 `SURFACE_BLOCK`。
 */

const DESCRIPTION = 'mt-2 text-sm leading-7 text-[var(--secondary)]'
const FACT_LABEL = 'text-[var(--secondary)]'

type BusyAction = 'create' | 'list' | 'detail'

type Failure = {
  message: string
  action: BusyAction
  /** 详情失败时重试要重放的快照；其余动作为空。 */
  snapshotId?: string
}

const ERROR_TITLE: Record<BusyAction, string> = {
  create: '没有创建备份',
  list: '没有读到备份列表',
  detail: '没有读到备份详情',
}

/** 千分位只影响显示；数值本身用后端返回的整数，不在这里换算单位。 */
const NUMBER = new Intl.NumberFormat('zh-CN')

function formatCount(value: number | null): string {
  return value === null ? '未知' : NUMBER.format(value)
}

function formatBytes(value: number | null): string {
  return value === null ? '未知' : `${NUMBER.format(value)} 字节`
}

function formatVersion(value: number | null): string {
  return value === null ? '未知' : `v${NUMBER.format(value)}`
}

/**
 * 一句话说明失败原因。
 *
 * `BackupApiError.message` 是后端的中文 `message`（HTTP 失败）；
 * `transport` 抛出的 `Error.message` 也是中文（例如「无法连接本地后端服务…」）。
 * 两者都不含凭据；都不认识时才落到通用文案，绝不把未知异常的 `String(error)` 原样回显。
 */
function describeFailure(error: unknown): string {
  if (error instanceof BackupApiError && error.message) return error.message
  if (error instanceof Error && error.message) return error.message
  return '读写备份时出错了，请重试。'
}

export function BackupsCard() {
  const [busy, setBusy] = useState<BusyAction | null>(null)
  const [error, setError] = useState<Failure | null>(null)
  const [created, setCreated] = useState<CreatedBackup | null>(null)
  const [list, setList] = useState<BackupList | null>(null)
  const [detail, setDetail] = useState<BackupDetail | null>(null)

  async function handleCreate() {
    if (busy !== null) return
    setBusy('create')
    setError(null)
    try {
      const result = await createBackup()
      setCreated(result)
      // 列表是服务端事实：创建成功后重新读一次，让新行出现在列表里。
      // 仍是同一次用户动作的一部分，不是挂载时的自动请求。
      try {
        setList(await listBackups())
      } catch (listError) {
        setError({ message: describeFailure(listError), action: 'list' })
      }
    } catch (createError) {
      setError({ message: describeFailure(createError), action: 'create' })
    } finally {
      setBusy(null)
    }
  }

  async function handleList() {
    if (busy !== null) return
    setBusy('list')
    setError(null)
    try {
      setList(await listBackups())
    } catch (listError) {
      setError({ message: describeFailure(listError), action: 'list' })
    } finally {
      setBusy(null)
    }
  }

  async function handleDetail(snapshotId: string) {
    if (busy !== null) return
    setBusy('detail')
    setError(null)
    try {
      setDetail(await getBackup(snapshotId))
    } catch (detailError) {
      setError({
        message: describeFailure(detailError),
        action: 'detail',
        snapshotId,
      })
    } finally {
      setBusy(null)
    }
  }

  function handleRetry() {
    if (error === null) return
    if (error.action === 'create') void handleCreate()
    else if (error.action === 'list') void handleList()
    else if (error.snapshotId !== undefined) void handleDetail(error.snapshotId)
  }

  const creating = busy === 'create'
  const readingList = busy === 'list'

  return (
    <section
      aria-label="备份"
      className={`${SURFACE_SECTION} p-5`}
      data-testid="backups-card"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className={SUBSECTION_TITLE}>备份</h3>
          <p className={DESCRIPTION}>
            将学习数据与已导入资料原件一起复制到本机备份目录；仅保存在本地，不会自动清理。只有点击「创建备份」时才会写入。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            onClick={() => void handleCreate()}
            disabled={busy !== null}
            aria-busy={creating}
            data-testid="backups-create"
          >
            {creating ? '正在备份…' : '创建备份'}
          </Button>
          <Button
            onClick={() => void handleList()}
            disabled={busy !== null}
            aria-busy={readingList}
            data-testid="backups-list"
          >
            {readingList ? '正在读取…' : '读取备份列表'}
          </Button>
        </div>
      </div>

      {error ? (
        <div className="mt-3 space-y-2">
          <p
            role="alert"
            data-testid="backups-error"
            className="rounded-card bg-[var(--error-bg)] px-4 py-3 text-sm text-[var(--error-text)]"
          >
            {ERROR_TITLE[error.action]}：{error.message}
          </p>
          <Button
            variant="ghost"
            onClick={handleRetry}
            disabled={busy !== null}
            data-testid="backups-retry"
          >
            重试
          </Button>
        </div>
      ) : null}

      {created ? (
        <div
          role="status"
          data-testid="backups-created"
          className={`${SURFACE_BLOCK} mt-3 px-4 py-3 text-sm text-[var(--secondary)]`}
        >
          <p className="font-medium text-[var(--ink)]">已创建备份 {created.snapshotId}</p>
          <p className="mt-1">
            {formatCount(created.fileCount)} 个文件，共 {formatBytes(created.totalBytes)}。
          </p>
          {created.consistent ? null : (
            <p className="mt-1">
              这次备份未通过完整性核对（发现 {created.problems.length} 项异常），建议在确认清楚前谨慎使用。
            </p>
          )}
        </div>
      ) : null}

      {list === null ? (
        <p data-testid="backups-not-read" className="mt-3 text-sm text-[var(--secondary)]">
          还没有读取备份列表。点「读取备份列表」查看本机已有的备份。
        </p>
      ) : list.backups.length === 0 ? (
        <p data-testid="backups-empty" className="mt-3 text-sm text-[var(--secondary)]">
          还没有备份。点「创建备份」会把当前学习数据与资料原件保存到本机备份目录。
        </p>
      ) : (
        <ul data-testid="backups-list-entries" className="mt-3 divide-y divide-[var(--border)]">
          {list.backups.map((entry) => (
            <BackupRow
              key={entry.snapshotId}
              entry={entry}
              disabled={busy !== null}
              onInspect={() => void handleDetail(entry.snapshotId)}
            />
          ))}
        </ul>
      )}

      {detail ? <BackupDetailBlock detail={detail} /> : null}

      {busy === 'detail' ? (
        <p role="status" data-testid="backup-detail-reading" className="mt-3 text-sm text-[var(--secondary)]">
          正在核对这个备份…
        </p>
      ) : null}

      <p className="mt-3 text-xs leading-6 text-[var(--secondary)]" data-testid="backups-restore-disabled">
        恢复还没有接入：目前仅支持创建、查看和核对本机备份，暂不提供在应用内直接恢复。
      </p>
    </section>
  )
}

function BackupRow({
  entry,
  disabled,
  onInspect,
}: {
  entry: BackupListEntry
  disabled: boolean
  onInspect: () => void
}) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-3">
      <div className="min-w-0">
        <p className="break-words font-mono text-xs text-[var(--ink)]">{entry.snapshotId}</p>
        <dl className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--secondary)]">
          <div className="flex gap-1">
            <dt className={FACT_LABEL}>创建时间</dt>
            <dd>{entry.createdAt ?? '未知'}</dd>
          </div>
          <div className="flex gap-1">
            <dt className={FACT_LABEL}>文件数</dt>
            <dd>{formatCount(entry.fileCount)}</dd>
          </div>
          <div className="flex gap-1">
            <dt className={FACT_LABEL}>总字节</dt>
            <dd>{formatBytes(entry.totalBytes)}</dd>
          </div>
        </dl>
        {entry.artifactPresent ? null : (
          <p className="mt-1 text-xs text-[var(--secondary)]">
            记录中有这份备份，但本机备份文件已不在原位置。
          </p>
        )}
        {entry.inLedger ? null : (
          <p className="mt-1 text-xs text-[var(--secondary)]">
            当前备份索引里没有它的记录（可能是早期留下的备份文件），但目录仍在，可以查看。
          </p>
        )}
      </div>
      <Button
        variant="ghost"
        onClick={onInspect}
        disabled={disabled}
        aria-label={`查看备份 ${entry.snapshotId}`}
      >
        查看
      </Button>
    </li>
  )
}

function BackupDetailBlock({ detail }: { detail: BackupDetail }) {
  return (
    <div
      data-testid="backup-detail"
      className={`${SURFACE_BLOCK} mt-3 px-4 py-3`}
    >
      <p className="text-sm font-medium text-[var(--ink)]">备份详情 {detail.snapshotId}</p>
      <dl className="mt-2 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <Fact label="备份时间" value={detail.createdAt ?? '未知'} />
        <Fact label="文件数" value={formatCount(detail.fileCount)} />
        <Fact label="总字节" value={formatBytes(detail.totalBytes)} />
        <Fact
          label="校验结论"
          value={
            detail.verified
              ? '通过（文件与数据核对完整）'
              : `未通过（发现 ${detail.problems.length} 项异常）`
          }
        />
        <Fact label="备份位置" value={detail.artifactPath ?? '未知'} />
      </dl>

      <details className="mt-3 border-t border-[var(--border-soft)] pt-2 text-xs text-[var(--secondary)]">
        <summary className="cursor-pointer font-medium text-[var(--secondary)] hover:text-[var(--ink)]">
          技术核对信息
        </summary>
        <dl className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-3">
          <Fact label="格式版本" value={formatVersion(detail.formatVersion)} />
          <Fact label="资料行数" value={formatCount(detail.documents)} />
          <Fact label="结构一致性" value={detail.consistent ? '一致' : '不一致'} />
        </dl>
      </details>

      {detail.problems.length > 0 ? (
        <div className="mt-3">
          <p className="text-sm font-medium text-[var(--ink)]">核对发现的问题</p>
          <ul className="mt-1 space-y-1 text-xs text-[var(--secondary)]">
            {detail.problems.map((problem, index) => (
              <li key={`${problem.code}-${problem.path ?? index}`} className="break-words">
                {problem.code}
                {problem.path ? ` · ${problem.path}` : ''}
                {typeof problem.violations === 'number'
                  ? ` · ${NUMBER.format(problem.violations)} 行外键冲突`
                  : ''}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {detail.rejectedLinks.length > 0 ? (
        <p className="mt-3 text-xs text-[var(--secondary)]">
          备份时未跟随 {formatCount(detail.rejectedLinks.length)} 个符号链接，这些链接不在快照中。
        </p>
      ) : null}
    </div>
  )
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex gap-2">
      <dt className="shrink-0 text-[var(--secondary)]">{label}</dt>
      <dd className="min-w-0 break-words text-[var(--ink)]">{value}</dd>
    </div>
  )
}
