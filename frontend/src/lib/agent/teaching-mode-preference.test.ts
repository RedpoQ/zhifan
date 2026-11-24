/**
 * 教学节奏偏好：会话/线程级，不是全局默认值。
 *
 * 断言的重点不是「能存下来」，而是**作用域隔离**：别的线程/对话存的值不能被
 * 读成当前节奏，否则用户换一个上下文就会被上一个上下文的意图接管。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  DEFAULT_TEACHING_MODE,
  TEACHING_MODE_STORAGE_KEY,
  forgetTeachingMode,
  readTeachingMode,
  resetTeachingModePreferences,
  resolveTeachingMode,
  teachingModeScopeKey,
  writeTeachingMode,
} from './teaching-mode-preference'

beforeEach(() => {
  localStorage.clear()
})

describe('作用域键', () => {
  it('线程优先于对话，都没有时不写盘', () => {
    expect(teachingModeScopeKey({ studyThreadId: 'th_1', conversationId: 'conv_1' })).toBe(
      'thread:th_1',
    )
    expect(teachingModeScopeKey({ conversationId: 'conv_1' })).toBe('conv:conv_1')
    expect(teachingModeScopeKey({})).toBeNull()
    // 空字符串/空白不是标识：不能变成 `conv:` 这种谁都能撞上的键。
    expect(teachingModeScopeKey({ conversationId: '  ' })).toBeNull()
  })
})

describe('按作用域存取', () => {
  it('同一个键读回同一个值，不同作用域互不可见', () => {
    writeTeachingMode({ studyThreadId: 'th_1' }, 'direct_answer')
    writeTeachingMode({ conversationId: 'conv_1' }, 'independent_practice')

    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBe('direct_answer')
    expect(readTeachingMode({ conversationId: 'conv_1' })).toBe('independent_practice')
    expect(readTeachingMode({ studyThreadId: 'th_2' })).toBeNull()
    expect(readTeachingMode({ conversationId: 'conv_2' })).toBeNull()
  })

  it('没有作用域时写入是 no-op（不产生无主的全局值）', () => {
    writeTeachingMode({}, 'independent_practice')
    expect(localStorage.getItem(TEACHING_MODE_STORAGE_KEY)).toBeNull()
    expect(resolveTeachingMode({})).toBe(DEFAULT_TEACHING_MODE)
  })

  it('解析顺序：线程自己的 → 该线程绑定对话的 → 默认', () => {
    writeTeachingMode({ conversationId: 'conv_1' }, 'direct_answer')
    // 线程还没有自己的选择时，沿用它的对话（同一段学习上下文）的节奏。
    expect(resolveTeachingMode({ studyThreadId: 'th_1', conversationId: 'conv_1' })).toBe(
      'direct_answer',
    )

    writeTeachingMode({ studyThreadId: 'th_1' }, 'independent_practice')
    expect(resolveTeachingMode({ studyThreadId: 'th_1', conversationId: 'conv_1' })).toBe(
      'independent_practice',
    )

    // 另一个线程 + 另一个对话：两个键都没有值 → 产品默认，而不是上一个上下文的。
    expect(resolveTeachingMode({ studyThreadId: 'th_2', conversationId: 'conv_2' })).toBe(
      DEFAULT_TEACHING_MODE,
    )
  })

  it('显式改回覆盖同一个键，不动别的键', () => {
    writeTeachingMode({ studyThreadId: 'th_1' }, 'direct_answer')
    writeTeachingMode({ studyThreadId: 'th_2' }, 'independent_practice')

    writeTeachingMode({ studyThreadId: 'th_1' }, 'guided')

    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBe('guided')
    expect(readTeachingMode({ studyThreadId: 'th_2' })).toBe('independent_practice')
  })

  it('forget 只删一个键', () => {
    writeTeachingMode({ studyThreadId: 'th_1' }, 'direct_answer')
    writeTeachingMode({ studyThreadId: 'th_2' }, 'guided')

    forgetTeachingMode({ studyThreadId: 'th_1' })

    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBeNull()
    expect(readTeachingMode({ studyThreadId: 'th_2' })).toBe('guided')
  })
})

describe('坏存储退化', () => {
  it('坏 JSON / 非对象 / 越界值都当作「没存过」，不抛错', () => {
    localStorage.setItem(TEACHING_MODE_STORAGE_KEY, 'not-json')
    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBeNull()

    localStorage.setItem(TEACHING_MODE_STORAGE_KEY, JSON.stringify(['guided']))
    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBeNull()

    // 逐条校验：一条脏值不牵连同一条目的合法值。
    localStorage.setItem(
      TEACHING_MODE_STORAGE_KEY,
      JSON.stringify({ 'thread:th_1': 'socratic', 'thread:th_2': 'direct_answer' }),
    )
    expect(readTeachingMode({ studyThreadId: 'th_1' })).toBeNull()
    expect(readTeachingMode({ studyThreadId: 'th_2' })).toBe('direct_answer')
  })

  it('存储不可用（隐私模式）时读返回 null，写不抛错', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    try {
      expect(() => writeTeachingMode({ studyThreadId: 'th_1' }, 'direct_answer')).not.toThrow()
      expect(readTeachingMode({ studyThreadId: 'th_1' })).toBeNull()
      expect(resolveTeachingMode({ studyThreadId: 'th_1' })).toBe(DEFAULT_TEACHING_MODE)
    } finally {
      getItem.mockRestore()
      setItem.mockRestore()
    }
  })

  it('reset 清空全部偏好（测试与显式重置用）', () => {
    writeTeachingMode({ studyThreadId: 'th_1' }, 'direct_answer')
    resetTeachingModePreferences()
    expect(localStorage.getItem(TEACHING_MODE_STORAGE_KEY)).toBeNull()
  })
})
