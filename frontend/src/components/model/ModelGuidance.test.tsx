import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import { ModelGuidance } from '@/components/model/ModelGuidance'
import { createApiError, isModelNotConfiguredError, ModelNotConfiguredError } from '@/lib/api-errors'
import {
  MODEL_GUIDANCE,
  MODEL_GUIDANCE_SETTINGS_TAB,
  modelGuidance,
  normalizeModelReason,
} from '@/lib/model-guidance'

function renderGuidance(reason?: string) {
  render(
    <MemoryRouter>
      <ModelGuidance reason={reason} />
    </MemoryRouter>,
  )
}

describe('ModelGuidance：一处引导，多处复用', () => {
  it.each([
    'no_profile',
    'no_active_provider',
    'no_credential',
    'credential_unreadable',
    'ai_disabled',
    'runtime_loading',
    'no_runtime',
    'unknown',
  ])('%s 的文案来自唯一所有者，且不说“模型出错了”', (reason) => {
    renderGuidance(reason)
    const block = screen.getByTestId('model-guidance')
    const guidance = modelGuidance(reason)

    expect(block).toHaveAttribute('data-model-reason', guidance.reason)
    expect(within(block).getByText(guidance.title)).toBeInTheDocument()
    expect(within(block).getByText(guidance.detail)).toBeInTheDocument()
    expect(block.textContent).not.toMatch(/出错|失败|异常/)
  })

  it.each(['no_profile', 'no_active_provider', 'no_credential', 'credential_unreadable', 'ai_disabled', 'unknown'])(
    '%s 给出设置入口，动作就是用户能做的那一步',
    (reason) => {
      renderGuidance(reason)
      const link = within(screen.getByTestId('model-guidance')).getByRole('link')

      expect(link).toHaveTextContent(modelGuidance(reason).action ?? '')
      expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
    },
  )

  it('no_runtime 不给出假动作：这一步用户改不了', () => {
    renderGuidance('no_runtime')

    expect(within(screen.getByTestId('model-guidance')).queryByRole('link')).toBeNull()
    expect(MODEL_GUIDANCE.no_runtime.action).toBeNull()
  })

  it('runtime_loading 不是失败，也不给动作：用户什么也不用做', () => {
    renderGuidance('runtime_loading')

    const block = screen.getByTestId('model-guidance')
    expect(within(block).queryByRole('link')).toBeNull()
    expect(MODEL_GUIDANCE.runtime_loading.action).toBeNull()
    expect(block.textContent).not.toMatch(/不可用|出错|失败|装配|运行时/)
  })

  it('状态词只说用户缺什么或能做什么，不用实现词', () => {
    // no_credential 缺的就是 API Key：用户据此能判断“我是不是少填了 Key”。
    expect(MODEL_GUIDANCE.no_credential.stateLabel).toContain('API Key')
    for (const guidance of Object.values(MODEL_GUIDANCE)) {
      expect(guidance.stateLabel).not.toMatch(/凭证|运行时|routing|profile/i)
    }
  })

  it('密钥无法读取与尚未填写 Key 分开：文案和动作都指向重新填写', () => {
    expect(modelGuidance('credential_unreadable').title).not.toBe(
      modelGuidance('no_credential').title,
    )
    expect(modelGuidance('credential_unreadable').detail).toContain('重新填写')
    expect(modelGuidance('credential_unreadable').action).toContain('重新填写')
    expect(modelGuidance('no_credential').action).not.toContain('重新填写')
  })

  it('未知或缺失的 reason 归到同一句通用引导，不透传服务端原话', () => {
    renderGuidance(undefined)
    expect(screen.getByTestId('model-guidance')).toHaveAttribute('data-model-reason', 'unknown')
    expect(normalizeModelReason('something_new')).toBe('unknown')
    expect(normalizeModelReason(null)).toBe('unknown')
  })

  it('heading=false 时不重复标题（面板自己用同一份文案渲染标题）', () => {
    render(
      <MemoryRouter>
        <ModelGuidance reason="no_credential" heading={false} />
      </MemoryRouter>,
    )

    expect(screen.queryByText(modelGuidance('no_credential').title)).toBeNull()
    expect(screen.getByText(modelGuidance('no_credential').detail)).toBeInTheDocument()
  })
})

describe('旧码值只在一处映射到同一个可识别错误', () => {
  it.each([
    ['AI_DISABLED', 'ai_disabled'],
    ['API_KEY_MISSING', 'no_credential'],
    ['PROVIDER_NOT_CONFIGURED', 'no_profile'],
    ['LLM_NOT_CONFIGURED', 'no_profile'],
  ])('%s → %s', (code, reason) => {
    const error = createApiError(code, '服务端原话')

    expect(isModelNotConfiguredError(error)).toBe(true)
    expect(error).toBeInstanceOf(ModelNotConfiguredError)
    expect((error as ModelNotConfiguredError).reason).toBe(reason)
    expect((error as ModelNotConfiguredError).code).toBe('MODEL_NOT_CONFIGURED')
  })

  it('新码值带 reason 时以 reason 为准', () => {
    const error = createApiError('MODEL_NOT_CONFIGURED', '服务端原话', 'no_active_provider')

    expect(isModelNotConfiguredError(error)).toBe(true)
    expect((error as ModelNotConfiguredError).reason).toBe('no_active_provider')
  })

  it('无关码值不受影响', () => {
    const error = createApiError('SOMETHING_ELSE', '其它失败')

    expect(isModelNotConfiguredError(error)).toBe(false)
    expect(error.message).toBe('其它失败')
  })
})
