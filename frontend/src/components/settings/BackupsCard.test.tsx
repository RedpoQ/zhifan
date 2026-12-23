import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { BackupsCard } from '@/components/settings/BackupsCard'
import { BACKUP_CREATE_TIMEOUT_MS, BACKUP_RESTORE_TIMEOUT_MS } from '@/lib/request-timeouts'

/**
 * 备份区（设置页「数据与备份」）的行为合同：创建 / 列出 / 查看，以及
 * **必须显式确认、绝不静默执行**的恢复（#713）。
 *
 * 这里只替换最外层 Transport，**不 mock client**：组件 + 真实 client 解码 +
 * 假响应体一起受测，所以「client 不再映射后端字段」这类漂移会让下面的列表/详情
 * 渲染断言直接红（而不是被一层 mock 挡住）。
 */
const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

/** 与 `backend/app/services/backup_service.py` 的响应同形（字段名照抄后端）。 */
const SNAPSHOT = 'backup_20261115T101500_ab12cd34'
const OLD_SNAPSHOT = 'backup_20261001T090000_00112233'
const CREATED_AT = '2026-11-15T10:15:00+00:00'
const ARTIFACT = `/data/backups/${SNAPSHOT}`

const listEntry = {
  snapshotId: SNAPSHOT,
  createdAt: CREATED_AT,
  formatVersion: 1,
  fileCount: 3,
  totalBytes: 2048,
  artifactPath: ARTIFACT,
  artifactPresent: true,
  inLedger: true,
}

const createdResponse = {
  snapshotId: SNAPSHOT,
  createdAt: CREATED_AT,
  artifactPath: ARTIFACT,
  fileCount: 3,
  totalBytes: 2048,
  consistent: true,
  schemaVersions: [11],
  rejectedLinks: [],
  missingSourceFiles: [],
  problems: [],
}

const detailResponse = {
  snapshotId: SNAPSHOT,
  artifactPath: ARTIFACT,
  formatVersion: 1,
  createdAt: CREATED_AT,
  fileCount: 3,
  totalBytes: 2048,
  consistent: true,
  documents: 2,
  schemaVersions: [11],
  verified: true,
  problems: [],
  rejectedLinks: [],
}

const restoredResponse = {
  snapshotId: SNAPSHOT,
  restoredFrom: ARTIFACT,
  documents: 2,
  schemaVersions: ['0001_baseline', '0011_backups'],
  migratedTo: ['0001_baseline', '0011_backups'],
  rebasedDocumentPaths: 2,
  verified: true,
  problems: [],
}

function respond(status: number, body: unknown) {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

function listResponse(backups: unknown[]) {
  return respond(200, { backupRoot: '/data/backups', databasePresent: true, backups })
}

function renderCard() {
  return render(<BackupsCard />)
}

function createButton() {
  return screen.getByTestId('backups-create')
}

function listButton() {
  return screen.getByTestId('backups-list')
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('备份区：不自动动作，恢复必须显式确认', () => {
  it('挂载时不发任何请求（不自动备份、不自动读取、不自动恢复）', () => {
    renderCard()

    // `useEffect` 里创建/恢复备份 = 禁止：挂载后没有发出一条请求。
    expect(transport.send).not.toHaveBeenCalled()

    expect(createButton()).toHaveTextContent('创建备份')
    expect(listButton()).toHaveTextContent('读取备份列表')
    expect(screen.getByTestId('backups-not-read')).toHaveTextContent('还没有读取备份列表')
  })

  it('点「恢复」只展开确认区，不确认就不发恢复请求', async () => {
    transport.send.mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    expect(transport.send).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: `恢复备份 ${SNAPSHOT}` }))

    const confirmGroup = await screen.findByTestId(`backups-restore-confirm-${SNAPSHOT}`)
    expect(confirmGroup).toHaveTextContent('恢复会覆盖当前数据')
    expect(confirmGroup).toHaveTextContent('备份之后新增或修改的内容会丢失')
    // 展开确认区不发任何请求，也没有后台静默恢复。
    expect(transport.send).toHaveBeenCalledTimes(1)
    expect(transport.send).not.toHaveBeenCalledWith(
      expect.objectContaining({ path: expect.stringContaining('/restore') }),
    )

    fireEvent.click(screen.getByTestId('backups-restore-cancel'))
    expect(screen.queryByTestId(`backups-restore-confirm-${SNAPSHOT}`)).toBeNull()
    expect(transport.send).toHaveBeenCalledTimes(1)
  })

  it('确认后才发恢复请求：带 confirm:true 与恢复窗口，成功后显示结果并刷新列表', async () => {
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockResolvedValueOnce(respond(200, restoredResponse))
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    fireEvent.click(screen.getByRole('button', { name: `恢复备份 ${SNAPSHOT}` }))
    await screen.findByTestId(`backups-restore-confirm-${SNAPSHOT}`)

    fireEvent.click(screen.getByTestId('backups-restore-confirm'))

    const notice = await screen.findByTestId('backups-restored')
    expect(notice).toHaveTextContent(`已从备份 ${SNAPSHOT} 恢复`)
    expect(notice).toHaveTextContent('2 份资料')
    expect(transport.send).toHaveBeenNthCalledWith(2, {
      method: 'POST',
      path: `/api/backups/${SNAPSHOT}/restore`,
      json: { confirm: true },
      timeoutMs: BACKUP_RESTORE_TIMEOUT_MS,
    })
    expect(transport.send).toHaveBeenNthCalledWith(3, { method: 'GET', path: '/api/backups' })
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('恢复中禁用按钮并如实显示状态，不做假进度', async () => {
    let finishRestore: (value: ReturnType<typeof respond>) => void = () => {}
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockReturnValueOnce(
        new Promise<ReturnType<typeof respond>>((resolve) => {
          finishRestore = resolve
        }),
      )
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    fireEvent.click(screen.getByRole('button', { name: `恢复备份 ${SNAPSHOT}` }))
    await screen.findByTestId(`backups-restore-confirm-${SNAPSHOT}`)

    fireEvent.click(screen.getByTestId('backups-restore-confirm'))

    expect(screen.getByTestId('backups-restoring')).toHaveTextContent('正在恢复')
    expect(screen.getByTestId('backups-restore-confirm')).toBeDisabled()
    expect(createButton()).toBeDisabled()
    fireEvent.click(screen.getByTestId('backups-restore-confirm'))
    fireEvent.click(createButton())
    // 进行中不允许并发第二次写动作。
    expect(transport.send).toHaveBeenCalledTimes(2)

    await act(async () => {
      finishRestore(respond(200, restoredResponse))
      await Promise.resolve()
    })

    expect(await screen.findByTestId('backups-restored')).toBeInTheDocument()
    expect(createButton()).not.toBeDisabled()
  })

  it('恢复失败：显示后端原因，不谎报成功；重试重放同一次恢复', async () => {
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockResolvedValueOnce(
        respond(409, {
          detail: {
            code: 'BACKUP_WRITER_ACTIVE',
            message: '检测到写入进程仍在运行，请先停止全部写入进程后再执行离线备份或恢复。',
          },
        }),
      )
      .mockResolvedValueOnce(respond(200, restoredResponse))
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    fireEvent.click(screen.getByRole('button', { name: `恢复备份 ${SNAPSHOT}` }))
    await screen.findByTestId(`backups-restore-confirm-${SNAPSHOT}`)
    fireEvent.click(screen.getByTestId('backups-restore-confirm'))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('没有恢复备份')
    expect(alert).toHaveTextContent('检测到写入进程仍在运行')
    expect(screen.queryByTestId('backups-restored')).toBeNull()

    fireEvent.click(screen.getByTestId('backups-retry'))

    await screen.findByTestId('backups-restored')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(transport.send).toHaveBeenNthCalledWith(3, {
      method: 'POST',
      path: `/api/backups/${SNAPSHOT}/restore`,
      json: { confirm: true },
      timeoutMs: BACKUP_RESTORE_TIMEOUT_MS,
    })
  })

  it('说明文字如实说清恢复会覆盖当前数据，且不是后台静默恢复', () => {
    renderCard()

    expect(screen.getByTestId('backups-restore-note')).toHaveTextContent('覆盖当前学习数据与资料')
    expect(screen.getByTestId('backups-restore-note')).toHaveTextContent('确认恢复')
    expect(screen.queryByText(/BACKUP_RESTORE_DISABLED/)).toBeNull()
  })
})

describe('创建备份是显式用户动作', () => {
  it('点击后才发请求，成功后新行出现在列表里（行内是后端真实字段）', async () => {
    transport.send
      .mockResolvedValueOnce(respond(200, createdResponse))
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    expect(transport.send).not.toHaveBeenCalled()

    fireEvent.click(createButton())

    const notice = await screen.findByTestId('backups-created')
    expect(notice).toHaveTextContent(`已创建备份 ${SNAPSHOT}`)
    expect(notice).toHaveTextContent('3 个文件')
    expect(notice).toHaveTextContent('2.0 KB')

    expect(transport.send).toHaveBeenNthCalledWith(1, {
      method: 'POST',
      path: '/api/backups',
      // 创建备份是长活，带自己的窗口（#538）。
      timeoutMs: BACKUP_CREATE_TIMEOUT_MS,
    })
    // 列表是服务端事实：创建成功后重新读一次（同一次用户动作内，不是挂载时）。
    expect(transport.send).toHaveBeenNthCalledWith(2, { method: 'GET', path: '/api/backups' })

    const rows = within(screen.getByTestId('backups-list-entries')).getAllByRole('listitem')
    expect(rows).toHaveLength(1)
    // 每个字段按值精确命中（不写成整段文本包含——快照 id 里也含数字，会假绿）。
    expect(within(rows[0]).getByText(SNAPSHOT)).toBeInTheDocument()
    expect(within(rows[0]).getByText(CREATED_AT)).toBeInTheDocument()
    expect(within(rows[0]).getByText('3')).toBeInTheDocument()
    expect(within(rows[0]).getByText('2.0 KB')).toBeInTheDocument()
  })

  it('创建中禁用按钮并如实显示状态（aria-busy + 文案），不做假进度', async () => {
    let finishCreate: (value: ReturnType<typeof respond>) => void = () => {}
    transport.send
      .mockReturnValueOnce(
        new Promise<ReturnType<typeof respond>>((resolve) => {
          finishCreate = resolve
        }),
      )
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(createButton())

    expect(createButton()).toBeDisabled()
    expect(createButton()).toHaveAttribute('aria-busy', 'true')
    expect(createButton()).toHaveTextContent('正在备份…')
    // 进行中不允许并发第二次创建。
    fireEvent.click(createButton())
    expect(transport.send).toHaveBeenCalledTimes(1)

    await act(async () => {
      finishCreate(respond(200, createdResponse))
      await Promise.resolve()
    })

    expect(createButton()).not.toBeDisabled()
    expect(createButton()).toHaveAttribute('aria-busy', 'false')
    expect(createButton()).toHaveTextContent('创建备份')
  })

  it('创建失败：一条可读错误 + 重试，且不把失败说成成功', async () => {
    transport.send
      .mockResolvedValueOnce(
        respond(507, {
          detail: { code: 'BACKUP_NO_SPACE', message: '磁盘空间不足，操作已中止，未留下部分结果。' },
        }),
      )
      .mockResolvedValueOnce(respond(200, createdResponse))
      .mockResolvedValueOnce(listResponse([listEntry]))

    renderCard()
    fireEvent.click(createButton())

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('磁盘空间不足，操作已中止，未留下部分结果。')
    expect(screen.queryByTestId('backups-created')).toBeNull()

    fireEvent.click(screen.getByTestId('backups-retry'))

    await screen.findByTestId('backups-created')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('列表：空是中性事实，失败是错误', () => {
  it('列表为空时显示中性空态，不是错误', async () => {
    transport.send.mockResolvedValueOnce(listResponse([]))

    renderCard()
    fireEvent.click(listButton())

    const empty = await screen.findByTestId('backups-empty')
    expect(empty).toHaveTextContent('还没有备份')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByTestId('backups-list-entries')).toBeNull()
  })

  it('后端不可用时给错误 + 重试，绝不显示「还没有备份」', async () => {
    transport.send
      .mockRejectedValueOnce(new Error('无法连接本地后端服务，请确认 http://127.0.0.1:8010 已启动。'))
      .mockResolvedValueOnce(listResponse([]))

    renderCard()
    fireEvent.click(listButton())

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('无法连接本地后端服务')
    // 失败与空态是两件事：这里不能出现「还没有备份」。
    expect(screen.queryByTestId('backups-empty')).toBeNull()

    fireEvent.click(screen.getByTestId('backups-retry'))

    // 重试成功后才是真正的空态。
    expect(await screen.findByTestId('backups-empty')).toHaveTextContent('还没有备份')
    expect(transport.send).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('列出磁盘上有、账本没记的旧快照：如实标注，不隐藏、不伪造创建时间', async () => {
    transport.send.mockResolvedValueOnce(
      listResponse([
        listEntry,
        {
          snapshotId: OLD_SNAPSHOT,
          createdAt: null,
          formatVersion: null,
          fileCount: null,
          totalBytes: null,
          artifactPath: `/data/backups/${OLD_SNAPSHOT}`,
          artifactPresent: true,
          inLedger: false,
        },
      ]),
    )

    renderCard()
    fireEvent.click(listButton())

    const rows = await screen.findAllByRole('listitem')
    expect(rows).toHaveLength(2)
    const old = rows.find((row) => row.textContent?.includes(OLD_SNAPSHOT))!
    expect(within(old).getAllByText('未知')).toHaveLength(3)
    expect(old).toHaveTextContent('当前备份索引里没有它的记录')
  })
})

describe('查看详情：只展示非敏感事实', () => {
  it('点「查看」才请求，展示时间/格式版本/文件数/总字节/校验结论', async () => {
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockResolvedValueOnce(respond(200, detailResponse))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    expect(transport.send).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: `查看备份 ${SNAPSHOT}` }))

    const detail = await screen.findByTestId('backup-detail')
    expect(transport.send).toHaveBeenNthCalledWith(2, { method: 'GET', path: `/api/backups/${SNAPSHOT}` })
    expect(within(detail).getByText(CREATED_AT)).toBeInTheDocument()
    expect(within(detail).getByText('格式版本')).toBeInTheDocument()
    expect(within(detail).getByText('v1')).toBeInTheDocument()
    expect(within(detail).getByText('文件数')).toBeInTheDocument()
    expect(within(detail).getByText('总字节')).toBeInTheDocument()
    expect(within(detail).getByText('2.0 KB（2,048 字节）')).toBeInTheDocument()
    expect(within(detail).getByText('校验结论')).toBeInTheDocument()
    expect(within(detail).getByText(/通过/)).toBeInTheDocument()
    expect(within(detail).getByText('资料行数')).toBeInTheDocument()
    expect(within(detail).getByText('结构一致性')).toBeInTheDocument()
    expect(within(detail).getByText(ARTIFACT)).toBeInTheDocument()
  })

  it('核对未通过时列出问题码，详情区不混入恢复动作', async () => {
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockResolvedValueOnce(
        respond(200, {
          ...detailResponse,
          consistent: false,
          verified: false,
          problems: [
            { code: 'BACKUP_MISSING_SOURCE', path: 'documents/doc_1/source.pdf' },
            { code: 'BACKUP_FOREIGN_KEYS', violations: 2 },
          ],
        }),
      )

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    fireEvent.click(screen.getByRole('button', { name: `查看备份 ${SNAPSHOT}` }))

    const detail = await screen.findByTestId('backup-detail')
    expect(within(detail).getByText(/未通过/)).toBeInTheDocument()
    expect(
      within(detail).getByText('BACKUP_MISSING_SOURCE · documents/doc_1/source.pdf'),
    ).toBeInTheDocument()
    expect(
      within(detail).getByText('BACKUP_FOREIGN_KEYS · 2 行外键冲突'),
    ).toBeInTheDocument()
    expect(within(detail).queryByRole('button', { name: /恢复/ })).toBeNull()
  })

  it('详情请求失败：错误可见 + 重试重放同一个快照', async () => {
    transport.send
      .mockResolvedValueOnce(listResponse([listEntry]))
      .mockResolvedValueOnce(
        respond(404, {
          detail: {
            code: 'BACKUP_NOT_FOUND',
            message: '备份不存在或已被移动。',
            details: { snapshotId: SNAPSHOT },
          },
        }),
      )
      .mockResolvedValueOnce(respond(200, detailResponse))

    renderCard()
    fireEvent.click(listButton())
    await screen.findByTestId('backups-list-entries')
    fireEvent.click(screen.getByRole('button', { name: `查看备份 ${SNAPSHOT}` }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('没有读到备份详情')
    expect(alert).toHaveTextContent('备份不存在或已被移动。')
    expect(screen.queryByTestId('backup-detail')).toBeNull()

    fireEvent.click(screen.getByTestId('backups-retry'))

    await screen.findByTestId('backup-detail')
    expect(transport.send).toHaveBeenCalledTimes(3)
    expect(transport.send).toHaveBeenNthCalledWith(3, {
      method: 'GET',
      path: `/api/backups/${SNAPSHOT}`,
    })
  })
})
