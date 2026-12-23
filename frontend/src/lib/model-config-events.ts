/**
 * 模型服务商 / 桌面配置写入后的变更通知。
 *
 * 单独一个无依赖模块，让设置侧写入方（`api.ts`、`desktop-config-api.ts`）只发出
 * 事实，不用反向导入 `use-model-readiness`（后者要读取 `desktop-config-api`）。
 * 读取方通过订阅这个通道作废并刷新共享状态。
 */

type ModelConfigChangedListener = () => void

const listeners = new Set<ModelConfigChangedListener>()

export function subscribeModelConfigChanged(
  listener: ModelConfigChangedListener,
): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function notifyModelConfigChanged(): void {
  for (const listener of listeners) {
    listener()
  }
}
