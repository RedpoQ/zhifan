/**
 * 教学节奏（`TeachingMode`）的**会话/线程级**偏好。
 *
 * 为什么它不是产品级默认值：`TeachingMode` 是「这一次对话里教练怎么带我」，
 * 同一周里线程 A 可能要先诊后教、线程 B 要直接拆解。把它做成一个全局设置
 * （设置页一项、或模块级默认值）会让「在 A 里选的节奏」静默覆盖「B 里的意图」，
 * 用户下一次发送时就拿到了错误的教法。所以只按**作用域**存储：
 *
 * | 作用域 | 键 | 何时读 | 何时写 |
 * | --- | --- | --- | --- |
 * | 学习线程 | `thread:<studyThreadId>` | `bindStudyThread`（切线程） | 用户显式改节奏 |
 * | 对话 | `conv:<conversationId>` | `recover`（恢复上次对话）/ 首次发送建对话 | 用户显式改节奏 |
 *
 * 失效规则（三条，都是**不给别的上下文做主**）：
 * 1. 只读当前作用域的值：线程优先，其次该线程绑定的对话，都没有就回到产品默认
 *    （`guided`）。别的线程/对话存的值永远不会被读成「当前节奏」。
 * 2. 用户显式改回任意模式都**覆盖**当前作用域那一条，不做「最近一次赢」的合并。
 * 3. 还没有任何作用域（全新、尚未发送的对话）时不写盘：那是「这次会话的即时
 *    选择」，等第一条 run 建出 `conversationId` 后再落到那个对话名下。
 *
 * 存储位置：`localStorage` 的独立命名空间（{@link TEACHING_MODE_STORAGE_KEY}），
 * 与 `zhifan.agent-session` 分开存。它不是事实源：清掉只会丢「上次用的节奏」，
 * 不丢消息、不丢运行；隐私模式/配额不足时退化为本次会话内的选择，不抛错。
 *
 * 边界：本模块不 import 任何 API 客户端，不发请求；服务端目前不回读某个对话的
 * 教学模式（见报告「后端依赖」），所以这里不假装它是服务端事实。
 */

import type { TeachingMode } from '@/lib/clients/agent'

/** 偏好存储键：独立命名空间，不与会话记忆（conversationId/runId）混在一起。 */
export const TEACHING_MODE_STORAGE_KEY = 'zhifan.agent-teaching-mode:v1'

/** 产品默认节奏：没有任何该作用域的选择时用它（后端同样以 `guided` 兜底）。 */
export const DEFAULT_TEACHING_MODE: TeachingMode = 'guided'

/** 可持久化的取值集合：越界/未知字符串一律当作「没有存过」。 */
export const TEACHING_MODES: readonly TeachingMode[] = [
  'guided',
  'direct_answer',
  'independent_practice',
]

/** 作用域：线程优先，其次对话；都由上层从当前会话快照里取，绝不从 URL 猜。 */
export type TeachingModeScope = {
  conversationId?: string | null
  studyThreadId?: string | null
}

export function isTeachingMode(value: unknown): value is TeachingMode {
  return typeof value === 'string' && (TEACHING_MODES as readonly string[]).includes(value)
}

function usableId(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

/**
 * 作用域键：`thread:<id>` / `conv:<id>`；两者都没有时返回 `null`
 * （= 还没有可归属的上下文，不写盘）。
 */
export function teachingModeScopeKey(scope: TeachingModeScope): string | null {
  const threadId = usableId(scope.studyThreadId)
  if (threadId) return `thread:${threadId}`
  const conversationId = usableId(scope.conversationId)
  if (conversationId) return `conv:${conversationId}`
  return null
}

type Store = Record<string, TeachingMode>

function readStore(): Store {
  try {
    const raw = globalThis.localStorage?.getItem(TEACHING_MODE_STORAGE_KEY)
    if (!raw) return {}
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const store: Store = {}
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      // 坏值逐条丢弃：一条脏数据不能把整份偏好清空，也不能顶替合法值。
      if (typeof key === 'string' && key && isTeachingMode(value)) store[key] = value
    }
    return store
  } catch {
    return {}
  }
}

function writeStore(store: Store): void {
  try {
    if (Object.keys(store).length === 0) {
      globalThis.localStorage?.removeItem(TEACHING_MODE_STORAGE_KEY)
      return
    }
    globalThis.localStorage?.setItem(TEACHING_MODE_STORAGE_KEY, JSON.stringify(store))
  } catch {
    // 隐私模式/配额不足：本次会话内仍然可用，只是刷新后回到默认。
  }
}

/** 该作用域的已存节奏；没有（或存储不可用）时返回 `null`，由调用方决定回落到哪。 */
export function readTeachingMode(scope: TeachingModeScope): TeachingMode | null {
  const key = teachingModeScopeKey(scope)
  if (!key) return null
  return readStore()[key] ?? null
}

/** 写入一个作用域的节奏。没有作用域（无线程也无对话）时是 no-op。 */
export function writeTeachingMode(scope: TeachingModeScope, mode: TeachingMode): void {
  const key = teachingModeScopeKey(scope)
  if (!key || !isTeachingMode(mode)) return
  const store = readStore()
  if (store[key] === mode) return
  store[key] = mode
  writeStore(store)
}

/** 丢掉一个作用域的节奏（目前只有测试与「显式重置」需要）。 */
export function forgetTeachingMode(scope: TeachingModeScope): void {
  const key = teachingModeScopeKey(scope)
  if (!key) return
  const store = readStore()
  if (!(key in store)) return
  delete store[key]
  writeStore(store)
}

/**
 * 解析一个作用域的**生效**节奏。
 *
 * 顺序：线程自己的 → 该线程绑定对话的 → 产品默认。这就是「切线程/切对话时
 * 那个模式失效」的实现：别的上下文的键不会被读到。
 */
export function resolveTeachingMode(scope: TeachingModeScope): TeachingMode {
  return (
    readTeachingMode({ studyThreadId: scope.studyThreadId })
    ?? readTeachingMode({ conversationId: scope.conversationId })
    ?? DEFAULT_TEACHING_MODE
  )
}

/** 只给测试用：清空全部偏好。 */
export function resetTeachingModePreferences(): void {
  try {
    globalThis.localStorage?.removeItem(TEACHING_MODE_STORAGE_KEY)
  } catch {
    // 同 writeStore：存储不可用时本来就没有东西可清。
  }
}
