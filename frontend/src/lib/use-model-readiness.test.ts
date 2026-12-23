import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getAgentCapability } from '@/lib/clients/agent'
import { getConfigStatus } from '@/lib/desktop-config-api'
import {
  MODEL_ASSEMBLING_RETRY_DELAYS_MS,
  MODEL_ASSEMBLING_SLOW_PROBE_MS,
  modelBlockedReasonOf,
  notifyModelConfigChanged,
  resetModelReadinessForTests,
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

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

// The capability read carries the desktop-config block, so these fixtures answer
// the way the backend now does and the separate read never fires (#1226).
const carriedDesktopConfig = { configured: true } as never

const readyCapability = {
  runtime_ready: true,
  profile_ready: true,
  credential_configured: true,
  reason: null,
  selectionReady: true,
  desktopConfig: carriedDesktopConfig,
}

const noCredentialCapability = {
  runtime_ready: true,
  profile_ready: true,
  credential_configured: false,
  reason: 'no_credential',
  selectionReady: false,
  desktopConfig: carriedDesktopConfig,
}

beforeEach(() => {
  resetModelReadinessForTests()
  getCapabilityMock.mockReset()
  getConfigStatusMock.mockReset()
  getConfigStatusMock.mockResolvedValue({ configured: true } as never)
})

afterEach(() => {
  resetModelReadinessForTests()
  vi.useRealTimers()
})

describe('useModelReadiness', () => {
  it('assembling 时按 400/800/1600/3200/5000ms 退避，预算用尽后转低频探测，refresh 重置计数', async () => {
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

    // 预算用尽不等于停手：「正在准备」是过渡态，用户能做的只有等（文案不给动作），
    // 所以换成低频探测。快到间隔时仍然不发；到点就再问一次。
    const fastBudget = 1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length
    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_SLOW_PROBE_MS - 1)
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(fastBudget)

    await act(async () => {
      vi.advanceTimersByTime(1)
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(fastBudget + 1)

    // 低频探测是持续的低频，不是只补一次：每过一个间隔就再问一次。
    for (const expected of [fastBudget + 2, fastBudget + 3]) {
      await act(async () => {
        vi.advanceTimersByTime(MODEL_ASSEMBLING_SLOW_PROBE_MS)
        await Promise.resolve()
      })
      expect(getCapabilityMock).toHaveBeenCalledTimes(expected)
    }

    // 用户主动 refresh 回到快速节奏：重读一次并把预算重新算起。
    await act(async () => {
      result.current.refresh()
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(fastBudget + 4)

    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_RETRY_DELAYS_MS[0])
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(fastBudget + 5)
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

describe('useModelReadiness 共享状态与配置变化', () => {
  it('同一配置的多个消费者共享一次能力与配置读取，并共享阻塞原因', async () => {
    const pending = deferred<unknown>()
    getCapabilityMock.mockReturnValue(pending.promise as never)

    const first = renderHook(() => useModelReadiness())
    const second = renderHook(() => useModelReadiness())

    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
    expect(first.result.current.loading).toBe(true)
    expect(second.result.current.loading).toBe(true)

    await act(async () => {
      pending.resolve(noCredentialCapability)
      await Promise.resolve()
    })

    await waitFor(() => expect(first.result.current.loading).toBe(false))
    expect(first.result.current.blockedReason).toBe('no_credential')
    expect(second.result.current.blockedReason).toBe('no_credential')
  })

  it('只在能力端点不带凭证事实时才回落到桌面配置读取', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      reason: null,
      selectionReady: true,
    } as never)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))

    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).toHaveBeenCalledTimes(1)
    expect(result.current.blockedReason).toBeNull()
  })

  it('同一应用生命周期内卸载再挂载复用缓存，不重复请求', async () => {
    getCapabilityMock.mockResolvedValue(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    first.unmount()

    const second = renderHook(() => useModelReadiness())
    expect(second.result.current.loading).toBe(false)
    expect(second.result.current.blockedReason).toBeNull()
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
  })

  it('refresh 会重新读取并同步所有消费者', async () => {
    getCapabilityMock
      .mockResolvedValueOnce(noCredentialCapability as never)
      .mockResolvedValueOnce(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.blockedReason).toBe('no_credential'))

    await act(async () => {
      first.result.current.refresh()
      await Promise.resolve()
    })

    await waitFor(() => expect(second.result.current.blockedReason).toBeNull())
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
  })

  it('配置变化通知会刷新所有消费者', async () => {
    getCapabilityMock
      .mockResolvedValueOnce(noCredentialCapability as never)
      .mockResolvedValueOnce(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.blockedReason).toBe('no_credential'))

    act(() => {
      notifyModelConfigChanged()
    })

    await waitFor(() => expect(second.result.current.blockedReason).toBeNull())
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
  })

  it('没有消费者时配置变化会作废缓存，下次挂载重新读取', async () => {
    getCapabilityMock
      .mockResolvedValueOnce(noCredentialCapability as never)
      .mockResolvedValueOnce(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.blockedReason).toBe('no_credential'))
    first.unmount()

    act(() => {
      notifyModelConfigChanged()
    })

    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(second.result.current.blockedReason).toBeNull())
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
  })

  it('零订阅时配置变化不打接口，下次挂载才读一次（可用结论也一样作废）', async () => {
    getCapabilityMock.mockResolvedValue(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    first.unmount()
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).not.toHaveBeenCalled()

    // 没人看的时候不许继续打接口：通知只作废缓存，不发请求。
    act(() => {
      notifyModelConfigChanged()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).not.toHaveBeenCalled()

    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(second.result.current.loading).toBe(false))
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
  })

  it('刷新后旧响应晚到不会覆盖新结果', async () => {
    const stale = deferred<unknown>()
    const fresh = deferred<unknown>()
    getCapabilityMock
      .mockReturnValueOnce(stale.promise as never)
      .mockReturnValueOnce(fresh.promise as never)

    const { result } = renderHook(() => useModelReadiness())
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      result.current.refresh()
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)

    await act(async () => {
      fresh.resolve(readyCapability)
      await Promise.resolve()
    })
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.blockedReason).toBeNull()

    await act(async () => {
      stale.resolve(noCredentialCapability)
      await Promise.resolve()
    })
    expect(result.current.blockedReason).toBeNull()
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
  })

  it('配置变化期间旧请求晚到也不会覆盖新配置结果', async () => {
    const stale = deferred<unknown>()
    const fresh = deferred<unknown>()
    getCapabilityMock
      .mockReturnValueOnce(stale.promise as never)
      .mockReturnValueOnce(fresh.promise as never)

    const { result } = renderHook(() => useModelReadiness())
    act(() => {
      notifyModelConfigChanged()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)

    await act(async () => {
      fresh.resolve(readyCapability)
      await Promise.resolve()
    })
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.blockedReason).toBeNull()

    await act(async () => {
      stale.resolve(noCredentialCapability)
      await Promise.resolve()
    })
    expect(result.current.blockedReason).toBeNull()
  })

  it('多个消费者的 assembling 轮询共享一个计时器与请求', async () => {
    vi.useFakeTimers()
    getCapabilityMock.mockResolvedValue({ runtime_state: 'assembling' } as never)

    const first = renderHook(() => useModelReadiness())
    const second = renderHook(() => useModelReadiness())

    await act(async () => {
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_RETRY_DELAYS_MS[0])
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
    expect(first.result.current.blockedReason).toBe('runtime_loading')
    expect(second.result.current.blockedReason).toBe('runtime_loading')
  })

  it('能力读取失败保持未知语义，refresh 后可恢复', async () => {
    getCapabilityMock
      .mockRejectedValueOnce(new Error('capability unavailable'))
      .mockResolvedValueOnce(readyCapability as never)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.blockedReason).toBeNull()

    await act(async () => {
      result.current.refresh()
      await Promise.resolve()
    })
    await waitFor(() => expect(getCapabilityMock).toHaveBeenCalledTimes(2))
    expect(result.current.blockedReason).toBeNull()
  })
})

describe('useModelReadiness 失败与订阅', () => {
  it('读取失败后重新挂载会重试一次，不会把错误事实永久缓存', async () => {
    getCapabilityMock
      .mockRejectedValueOnce(new Error('capability unavailable'))
      .mockResolvedValueOnce(readyCapability as never)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(getCapabilityMock).toHaveBeenCalledTimes(1))
    first.unmount()

    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(second.result.current.loading).toBe(false))
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
    expect(second.result.current.blockedReason).toBeNull()
  })

  it('上一个结论是不可用时重新挂载会再问一次，用可用结论缓存时不重复请求', async () => {
    getCapabilityMock.mockResolvedValue(noCredentialCapability as never)

    const blocked = renderHook(() => useModelReadiness())
    await waitFor(() => expect(blocked.result.current.blockedReason).toBe('no_credential'))
    blocked.unmount()

    // 用户很可能刚从设置里改完配置回来：不可用的结论不当缓存复用。
    const retry = renderHook(() => useModelReadiness())
    await waitFor(() => expect(getCapabilityMock).toHaveBeenCalledTimes(2))
    expect(retry.result.current.blockedReason).toBe('no_credential')
    retry.unmount()

    getCapabilityMock.mockResolvedValue(readyCapability as never)
    const usable = renderHook(() => useModelReadiness())
    await waitFor(() => expect(usable.result.current.blockedReason).toBeNull())
    usable.unmount()

    // 可用结论是答案本身：再次挂载只复用，不再问接口。
    const reused = renderHook(() => useModelReadiness())
    expect(reused.result.current.loading).toBe(false)
    expect(reused.result.current.blockedReason).toBeNull()
    expect(getCapabilityMock).toHaveBeenCalledTimes(3)
  })

  it('没有订阅者时不排 assembling 计时器，重新订阅才开始重读', async () => {
    vi.useFakeTimers()
    getCapabilityMock.mockResolvedValue({ runtime_state: 'assembling' } as never)

    const first = renderHook(() => useModelReadiness())
    await act(async () => {
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    first.unmount()

    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_RETRY_DELAYS_MS[0] * 4)
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)

    const second = renderHook(() => useModelReadiness())
    expect(second.result.current.blockedReason).toBe('runtime_loading')
    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_RETRY_DELAYS_MS[0])
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
  })

  it('已就绪可用时回到前台不重读（同一份状态只读一次）', async () => {
    getCapabilityMock.mockResolvedValue(readyCapability as never)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(result.current.blockedReason).toBeNull()

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    act(() => {
      Object.defineProperty(document, 'visibilityState', {
        configurable: true,
        get: () => 'visible',
      })
      document.dispatchEvent(new Event('visibilitychange'))
    })

    expect(getCapabilityMock).toHaveBeenCalledTimes(1)
    expect(getConfigStatusMock).not.toHaveBeenCalled()
  })

  it('结论不可用时回到前台仍要重读，不从设置返回就停在「没有模型」', async () => {
    getCapabilityMock
      .mockResolvedValueOnce(noCredentialCapability as never)
      .mockResolvedValueOnce(readyCapability as never)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.blockedReason).toBe('no_credential'))

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    await waitFor(() => expect(result.current.blockedReason).toBeNull())
    expect(getCapabilityMock).toHaveBeenCalledTimes(2)
  })

  it('装配中由退避预算负责，focus 不插队也不重置预算', async () => {
    vi.useFakeTimers()
    getCapabilityMock.mockResolvedValue({ runtime_state: 'assembling' } as never)

    renderHook(() => useModelReadiness())
    await act(async () => {
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(1)

    // 预算没有被 focus 打散：间隔按原序列逐段到点，之后交给低频探测。
    for (const [index, delay] of MODEL_ASSEMBLING_RETRY_DELAYS_MS.entries()) {
      await act(async () => {
        vi.advanceTimersByTime(delay)
        await Promise.resolve()
      })
      expect(getCapabilityMock).toHaveBeenCalledTimes(index + 2)
    }

    const fastBudget = 1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length
    await act(async () => {
      vi.advanceTimersByTime(MODEL_ASSEMBLING_SLOW_PROBE_MS)
      await Promise.resolve()
    })
    expect(getCapabilityMock).toHaveBeenCalledTimes(fastBudget + 1)
  })
})
