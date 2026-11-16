import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as desktopApi from '@/lib/desktop-api'
import { DesktopSettingsCard } from './DesktopSettingsCard'

vi.mock('@/lib/desktop-api', () => ({
  getDesktopConfig: vi.fn(),
  getConfigStatus: vi.fn(),
  listProviders: vi.fn(),
  updateDesktopConfig: vi.fn(),
  testConnection: vi.fn(),
  fetchProviderModels: vi.fn(),
}))

const savedConfig: desktopApi.DesktopConfig = {
  llm: {
    provider: 'deepseek', base_url: 'https://a.example/v1', model: 'deepseek-chat',
    enabled: true, has_api_key: true, masked_api_key: '••••••••',
    last_test_success: null, last_test_message: null,
  },
  backend_port: 8010,
}
const providers: desktopApi.ProviderInfo[] = [
  {
    id: 'deepseek', name: 'DeepSeek', default_base_url: 'https://a.example/v1',
    default_model: 'deepseek-chat', models: ['deepseek-chat', 'deepseek-reasoner'],
    models_source: 'builtin', api_format: 'openai-compatible',
    auth_header: 'Authorization: Bearer', supports_remote_models: true,
  },
  {
    id: 'mimo', name: 'MiMo', default_base_url: 'https://b.example/v1',
    default_model: 'mimo-v2.5-pro', models: ['mimo-v2.5-pro'],
    models_source: 'builtin', api_format: 'openai-compatible',
    auth_header: 'Authorization: Bearer', supports_remote_models: true,
  },
]

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: Error) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

function persistedConfig(
  config: desktopApi.DesktopConfig,
  state: desktopApi.ConfigState,
  message?: string,
): desktopApi.DesktopConfig {
  const lastTestSuccess = state === 'connected' ? true : state === 'failed' ? false : null
  const lastTestMessage = state === 'connected' || state === 'failed'
    ? message ?? (state === 'connected' ? '连接成功' : '连接失败')
    : null
  return {
    ...config,
    llm: { ...config.llm, last_test_success: lastTestSuccess, last_test_message: lastTestMessage },
  }
}

function mockPersistedConfig(config: desktopApi.DesktopConfig, state: desktopApi.ConfigState, message?: string) {
  const persisted = persistedConfig(config, state, message)
  vi.mocked(desktopApi.updateDesktopConfig).mockResolvedValue(persisted)
  vi.mocked(desktopApi.getDesktopConfig).mockResolvedValue(persisted)
}

const successfulTest: desktopApi.ConnectionTestResult = {
  success: true, applied: true, message: '连接成功', provider: 'deepseek', model: 'deepseek-chat',
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(desktopApi.getDesktopConfig).mockResolvedValue(savedConfig)
  vi.mocked(desktopApi.listProviders).mockResolvedValue(providers)
  vi.mocked(desktopApi.updateDesktopConfig).mockResolvedValue(savedConfig)
  vi.mocked(desktopApi.testConnection).mockResolvedValue(successfulTest)
})

describe('DesktopSettingsCard connection test applicability', () => {
  it.each(['clear', 'replacement', 'target'] as const)(
    'renders authoritative state when the backend discards success after external %s', async (change) => {
      mockPersistedConfig(savedConfig, 'connected')
      const pending = deferred<desktopApi.ConnectionTestResult>()
      vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
      const onConfigSaved = vi.fn()
      render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
      await screen.findByText('测试通过')
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))

      const currentConfig: desktopApi.DesktopConfig = { ...savedConfig, llm: {
        ...savedConfig.llm,
        ...(change === 'clear' ? { has_api_key: false, masked_api_key: null, enabled: false } : {}),
        ...(change === 'target' ? { provider: 'mimo', base_url: 'https://b.example/v1', model: 'mimo-v2.5-pro' } : {}),
      } }
      mockPersistedConfig(currentConfig, change === 'clear' ? 'unconfigured' : 'configured')
      await act(async () => pending.resolve({ ...successfulTest, applied: false }))

      expect(screen.getByText(change === 'clear' ? '未配置' : '已配置')).toBeInTheDocument()
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.queryByText('连接成功')).not.toBeInTheDocument()
      expect(screen.getByDisplayValue(currentConfig.llm.base_url)).toBeInTheDocument()
      expect(screen.getByRole('combobox')).toHaveValue(currentConfig.llm.model)
      if (change === 'clear') expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
      expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(2)
      expect(onConfigSaved).toHaveBeenCalledWith(expect.objectContaining({
        state: change === 'clear' ? 'unconfigured' : 'configured',
      }))
    },
  )

  it.each([
    { change: 'clear', success: true },
    { change: 'clear', success: false },
    { change: 'replacement', success: true },
    { change: 'replacement', success: false },
    { change: 'target', success: true },
    { change: 'target', success: false },
  ] as const)(
    'uses persisted state after applied=true and external $change (success=$success)',
    async ({ change, success }) => {
      const pending = deferred<desktopApi.ConnectionTestResult>()
      const configRefresh = deferred<desktopApi.DesktopConfig>()
      const onConfigSaved = vi.fn()
      const oldMessage = success ? 'old test succeeded' : 'old test failed'
      vi.mocked(desktopApi.testConnection).mockReturnValueOnce(pending.promise)
      mockPersistedConfig(savedConfig, 'connected')
      render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
      await screen.findByPlaceholderText('留空以保留原 Key')
      vi.mocked(desktopApi.getDesktopConfig).mockReturnValueOnce(configRefresh.promise)
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))

      await act(async () => pending.resolve({
        ...successfulTest,
        success,
        message: oldMessage,
        applied: true,
      }))
      await waitFor(() => expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(2))

      const currentConfig: desktopApi.DesktopConfig = change === 'clear'
        ? { ...savedConfig, llm: { ...savedConfig.llm, has_api_key: false, masked_api_key: null, enabled: false } }
        : change === 'target'
          ? { ...savedConfig, llm: {
            ...savedConfig.llm, provider: 'mimo', base_url: 'https://b.example/v1', model: 'mimo-v2.5-pro',
          } }
          // A key replacement has identical public target, mask, and presence fields.
          : savedConfig
      const refreshedState = change === 'clear'
        ? 'unconfigured'
        : change === 'target'
          ? success ? 'connected' : 'failed'
          : 'configured'
      const refreshed = persistedConfig(
        currentConfig,
        refreshedState,
        change === 'target' ? oldMessage : undefined,
      )
      await act(async () => configRefresh.resolve(refreshed))

      expect(screen.getByText(
        refreshedState === 'connected' ? '测试通过' : refreshedState === 'failed' ? '测试失败' : refreshedState === 'unconfigured' ? '未配置' : '已配置',
      )).toBeInTheDocument()
      expect(screen.getByDisplayValue(currentConfig.llm.base_url)).toBeInTheDocument()
      expect(screen.getByRole('combobox')).toHaveValue(currentConfig.llm.model)
      expect(screen.queryByText(oldMessage)).not.toBeInTheDocument()
      if (change === 'clear') {
        expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
      } else {
        expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
      }
      expect(onConfigSaved).toHaveBeenCalledWith(expect.objectContaining({
        state: refreshedState,
        provider: currentConfig.llm.has_api_key ? currentConfig.llm.provider : null,
        last_test_message: change === 'target' ? oldMessage : null,
      }))
      expect(desktopApi.getConfigStatus).not.toHaveBeenCalled()
    },
  )

  it.each(['connected', 'failed'] as const)(
    'invalidates cached %s status on identity edits', async (state) => {
      mockPersistedConfig(savedConfig, state)
      render(<DesktopSettingsCard />)
      await screen.findByText(state === 'connected' ? '测试通过' : '测试失败')
      fireEvent.click(screen.getByRole('checkbox'))
      expect(screen.getByText('未配置')).toBeInTheDocument()
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.queryByText('测试失败')).not.toBeInTheDocument()
    },
  )

  it.each(['key', 'provider', 'url'] as const)(
    'invalidates cached connected status on an unsaved %s edit', async (change) => {
      mockPersistedConfig(savedConfig, 'connected')
      render(<DesktopSettingsCard />)
      await screen.findByText('测试通过')
      if (change === 'key') fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'replacement-key' } })
      if (change === 'provider') fireEvent.click(screen.getByRole('button', { name: 'MiMo' }))
      if (change === 'url') fireEvent.change(screen.getByDisplayValue('https://a.example/v1'), { target: { value: 'https://b.example/v1' } })
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.getByText(change === 'key' ? '已配置' : '未配置')).toBeInTheDocument()
    },
  )

  it('keeps cached connected status on an unsaved model-only edit', async () => {
    mockPersistedConfig(savedConfig, 'connected')
    render(<DesktopSettingsCard />)
    await screen.findByText('测试通过')
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'deepseek-reasoner' } })
    expect(screen.getByText('测试通过')).toBeInTheDocument()
  })

  it('does not restore cached connected status after a key edit during save', async () => {
      mockPersistedConfig(savedConfig, 'connected')
      const save = deferred<desktopApi.DesktopConfig>()
      const onConfigSaved = vi.fn()
      render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
      await screen.findByText('测试通过')
      vi.mocked(desktopApi.updateDesktopConfig).mockReturnValueOnce(save.promise)
      fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
      fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'draft-key' } })
      await act(async () => save.resolve(savedConfig))
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.getByText('已配置')).toBeInTheDocument()
      expect(screen.getByLabelText('API Key')).toHaveValue('draft-key')
      expect(onConfigSaved).not.toHaveBeenCalled()
      expect(screen.getByRole('button', { name: '保存配置' })).toBeEnabled()
  })

  it('discards a successful old test after explicit clear and save', async () => {
    const pending = deferred<desktopApi.ConnectionTestResult>()
    vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
    const onConfigSaved = vi.fn()
    render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    expect(screen.getByRole('button', { name: '测试中...' })).toBeDisabled()

    const cleared = { ...savedConfig, llm: {
      ...savedConfig.llm, has_api_key: false, masked_api_key: null, enabled: false,
    } }
    mockPersistedConfig(cleared, 'unconfigured')
    fireEvent.click(screen.getByRole('checkbox', { name: '清除已保存的 API Key（保存后生效）' }))
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => expect(desktopApi.updateDesktopConfig).toHaveBeenCalledWith(expect.objectContaining({
      llm: expect.objectContaining({ api_key: null, enabled: false }),
    })))
    await screen.findByText('未配置')
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await act(async () => pending.resolve(successfulTest))
    expect(screen.getByText('未配置')).toBeInTheDocument()
    expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
    expect(screen.queryByText('连接成功')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '保存配置' })).toBeEnabled()
    expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(1)
    expect(onConfigSaved).toHaveBeenCalledTimes(1)
  })

  it.each(['key', 'provider', 'url', 'model'] as const)(
    'discards an old test after saving a %s change', async (change) => {
      const pending = deferred<desktopApi.ConnectionTestResult>()
      vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
      render(<DesktopSettingsCard />)
      await screen.findByPlaceholderText('留空以保留原 Key')
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))

      let updated = savedConfig
      if (change === 'provider') {
        fireEvent.click(screen.getByRole('button', { name: 'MiMo' }))
        updated = { ...savedConfig, llm: { ...savedConfig.llm,
          provider: 'mimo', base_url: 'https://b.example/v1', model: 'mimo-v2.5-pro',
        } }
      } else if (change === 'url') {
        fireEvent.change(screen.getByDisplayValue('https://a.example/v1'), { target: { value: 'https://b.example/v1' } })
        updated = { ...savedConfig, llm: { ...savedConfig.llm, base_url: 'https://b.example/v1' } }
      } else if (change === 'model') {
        fireEvent.change(screen.getByRole('combobox'), { target: { value: 'deepseek-reasoner' } })
        updated = { ...savedConfig, llm: { ...savedConfig.llm, model: 'deepseek-reasoner' } }
      }
      if (change !== 'model') {
        fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'replacement-key' } })
      }
      mockPersistedConfig(updated, 'configured')
      fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
      await waitFor(() => expect(desktopApi.updateDesktopConfig).toHaveBeenCalledWith(expect.objectContaining({
        llm: expect.objectContaining({
          provider: updated.llm.provider, base_url: updated.llm.base_url, model: updated.llm.model,
          api_key: change === 'model' ? undefined : 'replacement-key',
        }),
      })))
      await waitFor(() => expect(screen.getByLabelText('API Key')).toHaveValue(''))
      await act(async () => pending.resolve(successfulTest))
      expect(screen.getByText('已配置')).toBeInTheDocument()
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.queryByText('连接成功')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
      expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(1)
    },
  )

  it.each(['provider', 'url', 'key', 'clear'] as const)(
    'invalidates a test on an unsaved %s edit', async (change) => {
      const pending = deferred<desktopApi.ConnectionTestResult>()
      vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
      render(<DesktopSettingsCard />)
      await screen.findByPlaceholderText('留空以保留原 Key')
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
      if (change === 'provider') fireEvent.click(screen.getByRole('button', { name: 'MiMo' }))
      if (change === 'url') fireEvent.change(screen.getByDisplayValue('https://a.example/v1'), { target: { value: 'https://b.example/v1' } })
      if (change === 'key') fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'draft-key' } })
      if (change === 'clear') fireEvent.click(screen.getByRole('checkbox'))
      await act(async () => pending.resolve(successfulTest))
      expect(screen.queryByText('连接成功')).not.toBeInTheDocument()
      expect(screen.queryByText('测试通过')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: '测试中...' })).not.toBeInTheDocument()
      expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(1)
      if (change === 'key') expect(screen.getByLabelText('API Key')).toHaveValue('draft-key')
      if (change === 'clear') expect(screen.getByRole('checkbox')).toBeChecked()
    },
  )

  it.each(['older-first', 'newer-first'] as const)(
    'keeps the newer result when tests complete %s', async (order) => {
      const older = deferred<desktopApi.ConnectionTestResult>()
      const newer = deferred<desktopApi.ConnectionTestResult>()
      vi.mocked(desktopApi.testConnection).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
      const onConfigSaved = vi.fn()
      render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
      await screen.findByPlaceholderText('留空以保留原 Key')
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
      fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'newer-key' } })
      fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
      expect(desktopApi.testConnection).toHaveBeenCalledTimes(2)
      expect(desktopApi.testConnection).toHaveBeenLastCalledWith(expect.objectContaining({ api_key: 'newer-key' }))
      const finishOlder = () => older.resolve({ ...successfulTest, success: false, message: 'older failed' })
      if (order === 'older-first') {
        await act(async () => finishOlder())
        expect(screen.getByRole('button', { name: '测试中...' })).toBeDisabled()
        expect(screen.getByLabelText('API Key')).toHaveValue('newer-key')
        expect(onConfigSaved).not.toHaveBeenCalled()
      }
      mockPersistedConfig(savedConfig, 'connected', 'newer succeeded')
      await act(async () => newer.resolve({ ...successfulTest, message: 'newer succeeded' }))
      if (order === 'newer-first') await act(async () => finishOlder())
      expect(screen.getByText('测试通过')).toBeInTheDocument()
      expect(screen.getByText('newer succeeded')).toBeInTheDocument()
      expect(screen.queryByText('older failed')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
      expect(onConfigSaved).toHaveBeenCalledTimes(1)
      expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(2)
    },
  )

  it('discards an old completion invalidated during its config refresh', async () => {
    const configRefresh = deferred<desktopApi.DesktopConfig>()
    const onConfigSaved = vi.fn()
    render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    vi.mocked(desktopApi.getDesktopConfig).mockReturnValueOnce(configRefresh.promise)
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    await waitFor(() => expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(2))
    mockPersistedConfig({ ...savedConfig, llm: { ...savedConfig.llm, has_api_key: false, enabled: false } }, 'unconfigured')
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await screen.findByText('未配置')
    await act(async () => configRefresh.resolve(savedConfig))
    expect(screen.getByText('未配置')).toBeInTheDocument()
    expect(screen.queryByText('连接成功')).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    expect(onConfigSaved).toHaveBeenCalledTimes(1)
  })

  it('ignores an older rejected request without ending the newer loading state', async () => {
    const older = deferred<desktopApi.ConnectionTestResult>()
    const newer = deferred<desktopApi.ConnectionTestResult>()
    vi.mocked(desktopApi.testConnection).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'newer-key' } })
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    await act(async () => older.reject(new Error('old request failed')))
    expect(screen.queryByText('测试连接失败')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试中...' })).toBeDisabled()
    mockPersistedConfig(savedConfig, 'connected')
    await act(async () => newer.resolve(successfulTest))
    expect(screen.getByText('测试通过')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
  })

  it.each([true, false])('preserves normal test behavior for success=%s', async (success) => {
    const pending = deferred<desktopApi.ConnectionTestResult>()
    vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
    const onConfigSaved = vi.fn()
    render(<DesktopSettingsCard onConfigSaved={onConfigSaved} />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    expect(screen.getByRole('button', { name: '测试中...' })).toBeDisabled()
    const message = success ? 'normal success' : 'normal failure'
    mockPersistedConfig(savedConfig, success ? 'connected' : 'failed', message)
    await act(async () => pending.resolve({ ...successfulTest, success, message }))
    expect(screen.getByText(success ? '测试通过' : '测试失败')).toBeInTheDocument()
    expect(screen.getByText(success ? 'normal success' : 'normal failure')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
    expect(desktopApi.getDesktopConfig).toHaveBeenCalledTimes(2)
    expect(desktopApi.getConfigStatus).not.toHaveBeenCalled()
    expect(onConfigSaved).toHaveBeenCalledTimes(1)
  })

  it('keeps a GET /models test applicable after an unsaved model-only edit', async () => {
    const pending = deferred<desktopApi.ConnectionTestResult>()
    vi.mocked(desktopApi.testConnection).mockReturnValue(pending.promise)
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'deepseek-reasoner' } })
    expect(screen.getByRole('button', { name: '测试中...' })).toBeDisabled()
    mockPersistedConfig(savedConfig, 'connected')
    await act(async () => pending.resolve(successfulTest))
    expect(screen.getByText('测试通过')).toBeInTheDocument()
    expect(screen.getByRole('combobox')).toHaveValue('deepseek-reasoner')
  })
})

describe('DesktopSettingsCard credential intent', () => {
  it('retains a saved key for a model-only change', async () => {
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'deepseek-reasoner' } })
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => expect(desktopApi.updateDesktopConfig).toHaveBeenCalledWith({
      ...savedConfig,
      llm: { provider: 'deepseek', base_url: 'https://a.example/v1', model: 'deepseek-reasoner', enabled: true, api_key: undefined },
    }))
  })

  it('requires a new key after a provider change and saves the new target without enabling AI', async () => {
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: 'MiMo' }))
    expect(screen.getByPlaceholderText('输入 API Key')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => expect(desktopApi.updateDesktopConfig).toHaveBeenCalledWith(expect.objectContaining({
      llm: expect.objectContaining({ provider: 'mimo', api_key: undefined, enabled: false }),
    })))
  })

  it('only retains on the normalized saved URL', async () => {
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    const urlInput = screen.getByDisplayValue('https://a.example/v1')
    fireEvent.change(urlInput, { target: { value: '   ' } })
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
    fireEvent.change(urlInput, { target: { value: ' https://a.example/v1/ ' } })
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
    fireEvent.change(urlInput, { target: { value: 'https://b.example/v1' } })
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'new-target-key' } })
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
  })

  it('sends explicit null to clear and reflects the persisted removal', async () => {
    vi.mocked(desktopApi.updateDesktopConfig).mockResolvedValue({
      ...savedConfig, llm: { ...savedConfig.llm, has_api_key: false, masked_api_key: null, enabled: false },
    })
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('checkbox', { name: '清除已保存的 API Key（保存后生效）' }))
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '保存配置' }))
    await waitFor(() => expect(desktopApi.updateDesktopConfig).toHaveBeenCalledWith(expect.objectContaining({
      llm: expect.objectContaining({ api_key: null, enabled: false }),
    })))
    await waitFor(() => expect(screen.queryByRole('checkbox')).not.toBeInTheDocument())
    expect(screen.getByPlaceholderText('输入 API Key')).toBeInTheDocument()
  })

  it('refreshes the saved credential target after connection testing', async () => {
    render(<DesktopSettingsCard />)
    await screen.findByPlaceholderText('留空以保留原 Key')
    fireEvent.click(screen.getByRole('button', { name: 'MiMo' }))
    fireEvent.change(screen.getByLabelText('API Key'), { target: { value: 'new-target-key' } })
    mockPersistedConfig({
      ...savedConfig, llm: { ...savedConfig.llm, provider: 'mimo', base_url: 'https://b.example/v1', model: 'mimo-v2.5-pro' },
    }, 'connected')
    vi.mocked(desktopApi.testConnection).mockResolvedValueOnce({
      ...successfulTest, provider: 'mimo', model: 'mimo-v2.5-pro',
    })
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    await waitFor(() => expect(desktopApi.testConnection).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'mimo', base_url: 'https://b.example/v1', api_key: 'new-target-key',
    })))
    await screen.findByPlaceholderText('留空以保留原 Key')
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
  })
})

// ---------------------------------------------------------------------------
// A2：内容列窄时（Agent 面板打开、1200×800，内容列 ≈730px）状态徽标被压瘪折行。
// 徽标是「一眼可读的状态」，不能被左侧长文案挤成两行再裁掉；让左列可收缩、
// 徽标不参与收缩也不换行。
// ---------------------------------------------------------------------------
describe('DesktopSettingsCard status badge layout', () => {
  it('keeps the status badge on one line and out of the flex shrink', async () => {
    mockPersistedConfig(savedConfig, 'configured')
    render(<DesktopSettingsCard />)

    const badge = (await screen.findByText('已配置')).closest('span')
    expect(badge).not.toBeNull()
    // 不收缩（shrink-0）+ 不折行（whitespace-nowrap）：窄列下缩的是文案，不是状态。
    expect(badge).toHaveClass('shrink-0')
    expect(badge).toHaveClass('whitespace-nowrap')

    // 与徽标同行的左列必须允许收缩（min-w-0），否则 flex 只会去压徽标。
    const row = badge!.parentElement
    expect(row).not.toBeNull()
    expect(row!.firstElementChild).toHaveClass('min-w-0')
  })
})
