import { describe, expect, it } from 'vitest'

import type { AgentProvider } from '@/lib/api-types'
import {
  emptyProviderForm,
  formValuesFromProvider,
  parseModelIds,
  settleDefaultModel,
  toProviderRequest,
  validateProviderForm,
} from './provider-form'

const existingProvider: AgentProvider = {
  providerId: 'deepseek',
  name: 'DeepSeek',
  kind: 'api_key',
  protocol: 'openai-compatible',
  baseUrl: 'https://api.deepseek.com/v1',
  models: [
    { id: 'deepseek-chat', name: 'DeepSeek Chat', maxTokens: 64000 },
    { id: 'deepseek-reasoner', maxTokens: 32000 },
  ],
  currentModelId: 'deepseek-chat',
  credentialMasked: '••••••••',
  credentialConfigured: true,
  createdAt: '2026-11-13T00:00:00+00:00',
  updatedAt: '2026-11-13T00:00:00+00:00',
}

describe('parseModelIds', () => {
  it('splits lines and commas, trims, drops blanks and duplicates, keeps order', () => {
    expect(parseModelIds('b\n\n a , b,\nc ,')).toEqual(['b', 'a', 'c'])
  })
})

describe('validateProviderForm', () => {
  it('reports the required fields on an empty form', () => {
    expect(validateProviderForm(emptyProviderForm())).toEqual({
      name: '请填写服务商名称',
      baseUrl: '请填写服务地址',
      models: '请至少添加一个模型',
    })
  })

  it('rejects a baseUrl without http(s)', () => {
    const errors = validateProviderForm({
      ...emptyProviderForm(),
      name: 'Local',
      baseUrl: 'localhost:11434/v1',
      modelsText: 'model-a',
      currentModelId: 'model-b',
    })
    expect(errors.baseUrl).toContain('http://')
    // 默认模型不在清单里是保存时要顺延的事，不是错误（#212 裁决 2026-11-29）。
    expect(errors).toEqual({ baseUrl: expect.stringContaining('http://') })
  })

  it('accepts a complete form', () => {
    expect(
      validateProviderForm({
        ...emptyProviderForm(),
        name: 'Local',
        baseUrl: 'http://127.0.0.1:11434/v1',
        modelsText: 'model-a\nmodel-b',
        currentModelId: 'model-b',
      }),
    ).toEqual({})
  })
})

describe('settleDefaultModel', () => {
  it('moves a stale default to the first enabled model and reports the change', () => {
    const values = {
      ...emptyProviderForm(),
      modelsText: 'deepseek-flash',
      currentModelId: 'deepseek-v4-pro',
    }
    const settled = settleDefaultModel(values)

    expect(settled.values.currentModelId).toBe('deepseek-flash')
    expect(settled.adjustment).toEqual({ from: 'deepseek-v4-pro', to: 'deepseek-flash' })
    // 表单状态是 React 的：纯函数只能返回新值，不能就地改。
    expect(values.currentModelId).toBe('deepseek-v4-pro')
  })

  it('leaves an enabled default and an unset default alone', () => {
    const enabled = settleDefaultModel({
      ...emptyProviderForm(),
      modelsText: 'a\nb',
      currentModelId: 'b',
    })
    expect(enabled.values.currentModelId).toBe('b')
    expect(enabled.adjustment).toBeNull()

    const unset = settleDefaultModel({ ...emptyProviderForm(), modelsText: 'a\nb', currentModelId: '' })
    expect(unset.values.currentModelId).toBe('a')
    expect(unset.adjustment).toBeNull()
  })

  it('does not invent a default when the list is empty', () => {
    const settled = settleDefaultModel({
      ...emptyProviderForm(),
      modelsText: '  ',
      currentModelId: 'gone',
    })
    expect(settled.values.currentModelId).toBe('')
    // 零模型由 `errors.models` 拦下，这里没有可提示的「改为」。
    expect(settled.adjustment).toBeNull()
  })

  it('reports adjustment against savedDefault even after eager settlement', () => {
    const settled = settleDefaultModel(
      { ...emptyProviderForm(), modelsText: 'b', currentModelId: 'b' },
      'a',
    )
    expect(settled.values.currentModelId).toBe('b')
    expect(settled.adjustment).toEqual({ from: 'a', to: 'b' })
  })
})

describe('toProviderRequest', () => {
  it('omits apiKey when the field is blank, so the stored credential is kept', () => {
    const request = toProviderRequest({
      ...emptyProviderForm(),
      name: ' DeepSeek ',
      baseUrl: ' https://api.deepseek.com/v1 ',
      modelsText: 'deepseek-chat\n',
    })
    expect(request).toEqual({
      name: 'DeepSeek',
      kind: 'api_key',
      protocol: 'openai-compatible',
      authMode: 'api_key',
      baseUrl: 'https://api.deepseek.com/v1',
      models: [{ id: 'deepseek-chat' }],
      currentModelId: 'deepseek-chat',
    })
    expect('apiKey' in request).toBe(false)
    expect('clearCredential' in request).toBe(false)
  })

  it('sends a typed key, and clearCredential only when no new key is typed', () => {
    const withKey = toProviderRequest({
      ...emptyProviderForm(),
      name: 'P',
      baseUrl: 'https://p.example/v1',
      modelsText: 'm',
      apiKey: ' sk-fake ',
      clearCredential: true,
    })
    expect(withKey.apiKey).toBe('sk-fake')
    expect(withKey.clearCredential).toBeUndefined()

    const clearOnly = toProviderRequest({
      ...emptyProviderForm(),
      name: 'P',
      baseUrl: 'https://p.example/v1',
      modelsText: 'm',
      clearCredential: true,
    })
    expect(clearOnly.clearCredential).toBe(true)
    expect(clearOnly.apiKey).toBeUndefined()
  })

  it('keeps existing model metadata for ids the user did not touch', () => {
    const values = formValuesFromProvider(existingProvider)
    const request = toProviderRequest(values, existingProvider.models)
    expect(request.models).toEqual([
      { id: 'deepseek-chat', name: 'DeepSeek Chat', maxTokens: 64000 },
      { id: 'deepseek-reasoner', maxTokens: 32000 },
    ])
    expect(request.currentModelId).toBe('deepseek-chat')
  })

  it('never fills the apiKey field from a stored provider', () => {
    expect(formValuesFromProvider(existingProvider).apiKey).toBe('')
    expect(formValuesFromProvider(existingProvider).clearCredential).toBe(false)
  })
})
