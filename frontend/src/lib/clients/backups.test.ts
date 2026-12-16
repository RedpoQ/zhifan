import { beforeEach, describe, expect, it, vi } from 'vitest'

import { BACKUP_CREATE_TIMEOUT_MS, BACKUP_RESTORE_TIMEOUT_MS } from '@/lib/request-timeouts'
import * as client from './backups'
import {
  BackupApiError,
  backupPath,
  createBackup,
  getBackup,
  listBackups,
  restoreBackup,
} from './backups'

/**
 * 备份 client 的线上形状（`backend/app/api/backups.py` → `backup_service.py`）。
 *
 * 这里断言的是**后端真实字段名**，不是组件里的展示名：字段改名时这条测试先红，
 * 而不是等到设置页显示「未知」才发现漂移。
 */

const transport = vi.hoisted(() => ({
  send: vi.fn(),
  kind: 'http' as const,
}))

vi.mock('@/lib/transport', () => ({
  getTransport: () => transport,
}))

function respond(status: number, body: unknown): { status: number; contentType: string; text: string } {
  return {
    status,
    contentType: 'application/json',
    text: typeof body === 'string' ? body : JSON.stringify(body),
  }
}

beforeEach(() => {
  transport.send.mockReset()
})

describe('备份 client', () => {
  it('GET 列出：解码 backupRoot / databasePresent 与每行的账本与磁盘事实', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        backupRoot: '/data/backups',
        databasePresent: true,
        backups: [
          {
            snapshotId: 'backup_20261115T101500_ab12cd34',
            createdAt: '2026-11-15T10:15:00+00:00',
            formatVersion: 1,
            fileCount: 7,
            totalBytes: 2048,
            artifactPath: '/data/backups/backup_20261115T101500_ab12cd34',
            artifactPresent: true,
            inLedger: true,
          },
          {
            // 磁盘上有、账本没记的旧快照：字段可能为 null，不能被填成 0。
            snapshotId: 'backup_20261001T090000_00112233',
            createdAt: null,
            formatVersion: null,
            fileCount: null,
            totalBytes: null,
            artifactPath: '/data/backups/backup_20261001T090000_00112233',
            artifactPresent: true,
            inLedger: false,
          },
        ],
      }),
    )

    const result = await listBackups()

    expect(transport.send).toHaveBeenCalledWith({ method: 'GET', path: '/api/backups' })
    expect(result.backupRoot).toBe('/data/backups')
    expect(result.databasePresent).toBe(true)
    expect(result.backups).toEqual([
      {
        snapshotId: 'backup_20261115T101500_ab12cd34',
        createdAt: '2026-11-15T10:15:00+00:00',
        formatVersion: 1,
        fileCount: 7,
        totalBytes: 2048,
        artifactPath: '/data/backups/backup_20261115T101500_ab12cd34',
        artifactPresent: true,
        inLedger: true,
      },
      {
        snapshotId: 'backup_20261001T090000_00112233',
        createdAt: null,
        formatVersion: null,
        fileCount: null,
        totalBytes: null,
        artifactPath: '/data/backups/backup_20261001T090000_00112233',
        artifactPresent: true,
        inLedger: false,
      },
    ])
  })

  it('POST 创建：解码 consistent / schemaVersions / rejectedLinks / problems', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        snapshotId: 'backup_20261115T101500_ab12cd34',
        createdAt: '2026-11-15T10:15:00+00:00',
        artifactPath: '/data/backups/backup_20261115T101500_ab12cd34',
        fileCount: 3,
        totalBytes: 4096,
        consistent: true,
        schemaVersions: [1, 11],
        rejectedLinks: [{ path: 'documents/doc_1/link.pdf', kind: 'file' }],
        missingSourceFiles: [],
        problems: [],
      }),
    )

    const created = await createBackup()

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/backups',
      // 备份跟整库规模走，所以它带自己的窗口（#538），不是传输层兜底。
      timeoutMs: BACKUP_CREATE_TIMEOUT_MS,
    })
    expect(created.snapshotId).toBe('backup_20261115T101500_ab12cd34')
    expect(created.createdAt).toBe('2026-11-15T10:15:00+00:00')
    expect(created.artifactPath).toBe('/data/backups/backup_20261115T101500_ab12cd34')
    expect(created.fileCount).toBe(3)
    expect(created.totalBytes).toBe(4096)
    expect(created.consistent).toBe(true)
    expect(created.schemaVersions).toEqual([1, 11])
    expect(created.rejectedLinks).toEqual([{ path: 'documents/doc_1/link.pdf', kind: 'file' }])
    expect(created.missingSourceFiles).toEqual([])
    expect(created.problems).toEqual([])
  })

  it('GET 详情：解码 verified / documents / problems，路径对 id 做编码', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        snapshotId: 'backup_20261115T101500_ab12cd34',
        artifactPath: '/data/backups/backup_20261115T101500_ab12cd34',
        formatVersion: 1,
        createdAt: '2026-11-15T10:15:00+00:00',
        fileCount: 3,
        totalBytes: 4096,
        consistent: false,
        documents: 2,
        schemaVersions: [11],
        verified: false,
        problems: [{ code: 'BACKUP_MISSING_SOURCE', path: 'documents/doc_1/source.pdf' }],
        rejectedLinks: [],
      }),
    )

    const detail = await getBackup('backup_20261115T101500_ab12cd34')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'GET',
      path: '/api/backups/backup_20261115T101500_ab12cd34',
    })
    expect(detail).toEqual({
      snapshotId: 'backup_20261115T101500_ab12cd34',
      artifactPath: '/data/backups/backup_20261115T101500_ab12cd34',
      formatVersion: 1,
      createdAt: '2026-11-15T10:15:00+00:00',
      fileCount: 3,
      totalBytes: 4096,
      consistent: false,
      documents: 2,
      schemaVersions: [11],
      verified: false,
      problems: [{ code: 'BACKUP_MISSING_SOURCE', path: 'documents/doc_1/source.pdf' }],
      rejectedLinks: [],
    })
  })

  it('404 变成带状态码与后端码的领域错误（码不认识的也保留，不静默置 null）', async () => {
    transport.send.mockResolvedValueOnce(
      respond(404, {
        detail: {
          code: 'BACKUP_NOT_FOUND',
          message: '备份不存在或已被移动。',
          details: { snapshotId: 'backup_20260101T000000_deadbeef' },
        },
      }),
    )

    const failure = await getBackup('backup_20260101T000000_deadbeef').catch((error) => error)

    expect(failure).toBeInstanceOf(BackupApiError)
    expect(failure).toMatchObject({
      name: 'BackupApiError',
      status: 404,
      code: 'BACKUP_NOT_FOUND',
      message: '备份不存在或已被移动。',
      details: { snapshotId: 'backup_20260101T000000_deadbeef' },
    })
  })

  it('磁盘写满（507 BACKUP_NO_SPACE）保留码与状态，界面才能说清原因', async () => {
    transport.send.mockResolvedValueOnce(
      respond(507, {
        detail: { code: 'BACKUP_NO_SPACE', message: '磁盘空间不足，操作已中止，未留下部分结果。' },
      }),
    )

    await expect(createBackup()).rejects.toMatchObject({
      status: 507,
      code: 'BACKUP_NO_SPACE',
      message: '磁盘空间不足，操作已中止，未留下部分结果。',
    })
  })

  it('非 JSON 错误体只带状态码，不回显原始文本', async () => {
    transport.send.mockResolvedValueOnce(respond(502, '<html>bad gateway at /home/user</html>'))

    const failure = await createBackup().catch((error) => error)

    expect(failure).toBeInstanceOf(BackupApiError)
    expect(failure.status).toBe(502)
    expect(failure.code).toBeNull()
    expect(failure.message).toBe('备份请求失败（HTTP 502）。')
    expect(failure.message).not.toContain('/home/user')
  })

  it('响应缺少身份字段时报格式错误，而不是渲染一行「未知」', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { backups: [{ fileCount: 1 }] }))

    await expect(listBackups()).rejects.toMatchObject({
      name: 'BackupApiError',
      message: '备份响应格式不正确。',
    })
  })

  it('POST 恢复：带 confirm:true 与恢复窗口，解码恢复结果', async () => {
    transport.send.mockResolvedValueOnce(
      respond(200, {
        snapshotId: 'backup_20261115T101500_ab12cd34',
        restoredFrom: '/data/backups/backup_20261115T101500_ab12cd34',
        documents: 2,
        schemaVersions: ['0001_baseline', '0011_backups'],
        migratedTo: ['0001_baseline', '0011_backups'],
        rebasedDocumentPaths: 2,
        verified: true,
        problems: [],
      }),
    )

    const restored = await restoreBackup('backup_20261115T101500_ab12cd34')

    expect(transport.send).toHaveBeenCalledWith({
      method: 'POST',
      path: '/api/backups/backup_20261115T101500_ab12cd34/restore',
      json: { confirm: true },
      timeoutMs: BACKUP_RESTORE_TIMEOUT_MS,
    })
    expect(restored).toEqual({
      snapshotId: 'backup_20261115T101500_ab12cd34',
      restoredFrom: '/data/backups/backup_20261115T101500_ab12cd34',
      documents: 2,
      schemaVersions: ['0001_baseline', '0011_backups'],
      migratedTo: ['0001_baseline', '0011_backups'],
      rebasedDocumentPaths: 2,
      verified: true,
      problems: [],
    })
  })

  it('恢复被拒绝时保留后端码与状态（确认缺失 / 写入进行中）', async () => {
    transport.send.mockResolvedValueOnce(
      respond(409, {
        detail: {
          code: 'BACKUP_WRITER_ACTIVE',
          message: '检测到写入进程仍在运行，请先停止全部写入进程后再执行离线备份或恢复。',
        },
      }),
    )

    const failure = await restoreBackup('backup_20261115T101500_ab12cd34').catch(
      (error) => error,
    )

    expect(failure).toBeInstanceOf(BackupApiError)
    expect(failure).toMatchObject({
      status: 409,
      code: 'BACKUP_WRITER_ACTIVE',
      message: '检测到写入进程仍在运行，请先停止全部写入进程后再执行离线备份或恢复。',
    })
  })

  it('恢复响应缺少身份字段时报格式错误，而不是渲染一行「未知」', async () => {
    transport.send.mockResolvedValueOnce(respond(200, { documents: 2 }))

    await expect(restoreBackup('backup_20261115T101500_ab12cd34')).rejects.toMatchObject({
      name: 'BackupApiError',
      message: '备份响应格式不正确。',
    })
  })

  it('client 导出面包含恢复函数', () => {
    expect(Object.keys(client).sort()).toEqual([
      'BackupApiError',
      'backupPath',
      'createBackup',
      'getBackup',
      'listBackups',
      'restoreBackup',
    ])
  })

  it('backupPath 对 id 做编码', () => {
    expect(backupPath('backup_1')).toBe('/api/backups/backup_1')
    expect(backupPath('a b')).toBe('/api/backups/a%20b')
  })
})
