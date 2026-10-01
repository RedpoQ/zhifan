import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(desktopApi.getDesktopConfig).mockResolvedValue(savedConfig)
  vi.mocked(desktopApi.getConfigStatus).mockResolvedValue({
    configured: true, provider: 'deepseek', has_api_key: true,
    base_url: savedConfig.llm.base_url, model: savedConfig.llm.model,
    llm_enabled: true, state: 'configured', last_test_message: null,
  })
  vi.mocked(desktopApi.listProviders).mockResolvedValue(providers)
  vi.mocked(desktopApi.updateDesktopConfig).mockResolvedValue(savedConfig)
  vi.mocked(desktopApi.testConnection).mockResolvedValue({
    success: true, message: '连接成功', provider: 'deepseek', model: 'deepseek-chat',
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
    vi.mocked(desktopApi.getDesktopConfig).mockResolvedValue({
      ...savedConfig, llm: { ...savedConfig.llm, provider: 'mimo', base_url: 'https://b.example/v1', model: 'mimo-v2.5-pro' },
    })
    fireEvent.click(screen.getByRole('button', { name: '测试连接' }))
    await waitFor(() => expect(desktopApi.testConnection).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'mimo', base_url: 'https://b.example/v1', api_key: 'new-target-key',
    })))
    await screen.findByPlaceholderText('留空以保留原 Key')
    expect(screen.getByRole('button', { name: '测试连接' })).toBeEnabled()
  })
})
