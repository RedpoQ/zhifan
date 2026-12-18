import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getAgentCapability } from '@/lib/clients/agent'
import { getConfigStatus } from '@/lib/desktop-config-api'
import {
  MODEL_ASSEMBLING_RETRY_DELAYS_MS,
  modelBlockedReasonOf,
  useModelReadiness,
} from './use-model-readiness'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, getAgentCapability: vi.fn() }
})

vi.mock('@/lib/desktop-config-api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/desktop-config-api')>()
  return { ...actual, getConfigStatus: vi.fn() }
})

const getCapabilityMock = vi.mocked(getAgentCapability)
const getConfigStatusMock = vi.mocked(getConfigStatus)

beforeEach(() => {
  getCapabilityMock.mockReset()
  getConfigStatusMock.mockReset()
  getConfigStatusMock.mockResolvedValue({ configured: true } as never)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useModelReadiness', () => {
  it('assembling 时按 400/800/1600/3200/5000ms 退避重试并有上限，refresh 重置计数', async () => {
    vi.useFakeTimers()
    getCapabilityMock.mockResolvedValue({ runtime_state: 'assembling' } as never)
    const { result } = renderHook(() => useModelReadiness())

    await act(async () => {
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(result.current.loading).toBe(false)

    for (const [index, delay] of MODEL_ASSEMBLING_RETRY_DELAYS_MS.entries()) {
      await act(async () => {
        vi.advanceTimersByTime(delay - 1)
        await Promise.resolve()
      })
      expect(getCapabilityMock).toHaveBeenCalledTimes(index + 1)
      await act(async () => {
        vi.advanceTimersByTime(1)
        await Promise.resolve()
      })
      expect(getCapabilityMock).toHaveBeenCalledTimes(index + 2)
    }

    await act(async () => {
      vi.advanceTimersByTime(60_000)
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length)

    await act(async () => {
      result.current.refresh()
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(2 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length)
  })

  it('把 no_credential + 密钥不可读映射为 credential_unreadable 并调用 onLoaded', async () => {
    const onLoaded = vi.fn()
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: 'no_credential',
      selectionReady: false,
      authStatus: 'credential_unreadable',
      credentialReadable: false,
    } as never)
    const { result } = renderHook(() => useModelReadiness({ onLoaded }))

    await waitFor(() => expect(result.current.blockedReason).toBe('credential_unreadable'))
    expect(onLoaded).toHaveBeenCalled()
    expect(result.current.loading).toBe(false)
  })

  it('modelBlockedReasonOf 对可用状态返回 null', () => {
    expect(
      modelBlockedReasonOf({
        runtime_ready: true,
        profile_ready: true,
        credential_configured: true,
        reason: null,
        selectionReady: true,
      } as never),
    ).toBeNull()
  })
})
