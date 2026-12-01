import { getUnitsPolicy } from '@/lib/api'

/**
 * 教学组织是否为按需的显式动作。
 *
 * 开关只有一处事实源：后端 `app/services/units_policy.py`，前端经
 * `GET /api/units-policy` 读到同一个值。前端不自己读环境变量，否则两侧会分叉。
 *
 * 读取失败时回落到「关闭」（旧行为）：一次读不到不等于产品语义改变，而旧行为是
 * 有回退意义的那一条。这一次读取在本会话内只做一次，页面不会因重复请求而抖动。
 */
export type UnitsPolicy = {
  onDemand: boolean
}

const FALLBACK_POLICY: UnitsPolicy = { onDemand: false }

let pending: Promise<UnitsPolicy> | null = null

export function readUnitsPolicy(): Promise<UnitsPolicy> {
  if (!pending) {
    pending = getUnitsPolicy()
      .then((response) => ({ onDemand: response.onDemand === true }))
      .catch(() => FALLBACK_POLICY)
  }
  return pending
}

/** 测试用：清掉会话缓存，让下一次读取重新问后端。 */
export function resetUnitsPolicyCache(): void {
  pending = null
}
