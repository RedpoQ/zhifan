/**
 * 应用级模型就绪状态的测试重置登记处。
 *
 * 共享缓存在模块级，跨用例存活；而 `src/test/setup.ts` 必须在**不引入**
 * `clients/agent`、`desktop-config-api` 的前提下重置它——setup 先于用例的
 * `vi.mock` 生效加载，一旦它把被 mock 的模块链预先装载，用例里的 mocking 就
 * 不再拦截那份实例。所以这里只放一个不依赖任何业务模块的登记表：拥有状态的
 * 模块在装载时登记自己的重置函数，setup 在每个用例后调用一次。
 */

type ModelReadinessReset = () => void

const resets = new Set<ModelReadinessReset>()

export function registerModelReadinessReset(reset: ModelReadinessReset): void {
  resets.add(reset)
}

export function resetRegisteredModelReadiness(): void {
  for (const reset of resets) reset()
}
