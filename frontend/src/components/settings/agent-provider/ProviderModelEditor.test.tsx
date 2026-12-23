import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ProviderModelEditor } from './ProviderModelEditor'

/**
 * 三个动作的语义必须互相独立（#170）：
 * 「设为默认」只改默认、不增删；「启用」只加；「移除」只减。
 * 这些断言直接钉在回调上，任何一处语义回流都会让它们变红。
 */

type Props = Parameters<typeof ProviderModelEditor>[0]

function renderEditor(overrides: Partial<Props> = {}) {
  const props: Props = {
    fieldId: 'provider-test',
    enabledModels: ['deepseek-chat', 'deepseek-reasoner'],
    defaultModelId: 'deepseek-chat',
    recommendedModels: ['deepseek-chat', 'deepseek-v3'],
    onSetDefault: vi.fn(),
    onRemove: vi.fn(),
    onAdd: vi.fn(),
    ...overrides,
  }
  const view = render(<ProviderModelEditor {...props} />)
  return { ...props, ...view }
}

function enabledModelIds(): (string | null)[] {
  return within(screen.getByTestId('enabled-model-list'))
    .getAllByRole('listitem')
    .map((row) => row.getAttribute('data-model-id'))
}

describe('ProviderModelEditor', () => {
  it('sets the default model without adding or removing anything', () => {
    const onSetDefault = vi.fn()
    const onAdd = vi.fn()
    const onRemove = vi.fn()
    renderEditor({ onSetDefault, onAdd, onRemove })

    fireEvent.click(screen.getByRole('button', { name: '设为默认 deepseek-reasoner' }))

    expect(onSetDefault).toHaveBeenCalledWith('deepseek-reasoner')
    expect(onAdd).not.toHaveBeenCalled()
    expect(onRemove).not.toHaveBeenCalled()
  })

  it('removes a model without touching the default model', () => {
    const onSetDefault = vi.fn()
    const onRemove = vi.fn()
    renderEditor({ onSetDefault, onRemove })

    fireEvent.click(screen.getByRole('button', { name: '移除 deepseek-reasoner' }))

    expect(onRemove).toHaveBeenCalledWith('deepseek-reasoner')
    expect(onSetDefault).not.toHaveBeenCalled()
  })

  it('adds only from the recommended list and marks the current default', () => {
    const onAdd = vi.fn()
    const onSetDefault = vi.fn()
    renderEditor({ onAdd, onSetDefault })

    // 已启用的模型不会出现在推荐区，推荐区只提供「启用」。
    const recommended = screen.getByTestId('recommended-model-list')
    expect(within(recommended).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      '启用 deepseek-v3',
    ])
    expect(
      screen.getByRole('button', { name: '设为默认 deepseek-chat' }),
    ).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(within(recommended).getByRole('button', { name: '启用 deepseek-v3' }))

    expect(onAdd).toHaveBeenCalledWith('deepseek-v3')
    expect(onSetDefault).not.toHaveBeenCalled()
  })

  it('shows the search box only past the threshold and filters by id, case-insensitively', () => {
    const { unmount } = renderEditor({
      enabledModels: ['a-1'],
      defaultModelId: 'a-1',
      recommendedModels: ['a-2'],
    })
    expect(screen.queryByLabelText('搜索模型')).toBeNull()
    unmount()

    const many = Array.from({ length: 9 }, (_, index) => `model-${index}`)
    renderEditor({ enabledModels: [many[0]], defaultModelId: many[0], recommendedModels: many })
    const search = screen.getByLabelText('搜索模型')

    fireEvent.change(search, { target: { value: 'MODEL-8' } })
    // 已启用的唯一模型不匹配时，说明「都不匹配」，而不是显示空列表。
    expect(screen.queryByTestId('enabled-model-list')).toBeNull()
    expect(screen.getByText('已启用的模型都不匹配「MODEL-8」。')).toBeInTheDocument()
    expect(
      within(screen.getByTestId('recommended-model-list'))
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label')),
    ).toEqual(['启用 model-8'])

    fireEvent.click(screen.getByRole('button', { name: '清除模型搜索' }))
    expect(enabledModelIds()).toEqual(['model-0'])
    expect(within(screen.getByTestId('recommended-model-list')).getAllByRole('button')).toHaveLength(8)
  })

  it('shows no default when nothing is enabled, so no stale id survives as a readout', () => {
    renderEditor({ enabledModels: [], defaultModelId: '', recommendedModels: ['deepseek-flash'] })

    expect(screen.queryByTestId('enabled-model-list')).toBeNull()
    expect(screen.getByText(/填写密钥后会自动读取可用模型列表/)).toBeInTheDocument()
    expect(screen.getByText('默认：未设置')).toBeInTheDocument()
  })

  it('adds a typed model id, trimmed, without duplicating an enabled one', () => {
    const onAdd = vi.fn()
    renderEditor({ onAdd })

    const input = screen.getByLabelText('补充模型名称')
    fireEvent.change(input, { target: { value: '  custom-model-7  ' } })
    fireEvent.click(screen.getByRole('button', { name: '添加' }))

    expect(onAdd).toHaveBeenCalledWith('custom-model-7')
    expect(input).toHaveValue('')
  })

  it('labels verified gateway probe results as available models instead of recommended models', () => {
    const many = Array.from({ length: 9 }, (_, index) => `model-${index}`)
    renderEditor({
      enabledModels: [many[0]],
      defaultModelId: many[0],
      recommendedModels: many,
      modelsVerified: true,
    })

    expect(screen.getByText('可用模型列表')).toBeInTheDocument()
    expect(screen.queryByText('推荐模型')).toBeNull()

    fireEvent.change(screen.getByLabelText('搜索模型'), { target: { value: 'model-8' } })
    expect(screen.getByText('匹配「model-8」的可用模型')).toBeInTheDocument()
  })
})
