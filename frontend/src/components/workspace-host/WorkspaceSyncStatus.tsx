/**
 * 工作区布局同步状态：冲突与保存失败的**唯一**可见出口。
 *
 * 只做展示（`docs/ARCHITECTURE_CONTRACT.md` §2.2「组件」行）：状态词表归
 * `lib/workspace/workspace-persistence.ts` 的 `WorkspacePersistenceStatus`，决策归
 * 控制器的 `keepLocal()` / `useRemote()` / `retry()`。本组件不判断版本、不重试、
 * 不读写 store，只把两种「需要用户出面」的状态画成一处可见、可键盘到达的控件。
 *
 * 为什么大多数状态**整块不渲染**：
 * - `unavailable`（浏览器里后端没起、桌面端没连上、工作区尚未由本地服务初始化）按
 *   合同要静默降级成纯本地布局，任何「连接失败」字样都是噪声；
 * - `idle` / `loading` / `saving` / `saved` 是正常路径，布局是本地状态，用户不需要
 *   为每次落盘分心。
 *
 * 因此只剩两种：冲突要用户**做一个选择**，失败要用户**做一次动作**（重试）。
 *
 * 无障碍：状态各有整句文案，不靠颜色表意；两个动作都是原生 `<button>`（Tab 可达、
 * Enter/Space 可触发），按钮名说明结果是「保留本地布局」还是「采用服务端布局」。
 */

import type { WorkspacePersistenceStatus } from '@/lib/workspace/workspace-persistence'

export type WorkspaceSyncStatusProps = {
  status: WorkspacePersistenceStatus
  /** 冲突决策：用本地布局覆盖服务端。 */
  onKeepLocal?: () => void
  /** 冲突决策：放弃本地改动，采用服务端布局。 */
  onUseRemote?: () => void
  /** 保存失败后重试同一个待保存状态。 */
  onRetry?: () => void
}

const PANEL_CLASS =
  'flex flex-wrap items-center gap-2 rounded-control border px-3 py-2 text-xs'

const BUTTON_CLASS =
  // 色不用另写：`border-current` + 继承的正文色 = 外层状态色（对状态底色 6.37:1 / 7.24:1），
  // 所以按钮边界和文字在同一抹色上，不靠“白底白边”区分（那对外层浅色底只有 1.0–1.5:1）。
  'min-h-6 rounded-control border border-current px-2 py-1 font-medium hover:bg-[var(--panel-bg)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]'

export function WorkspaceSyncStatus({
  status,
  onKeepLocal,
  onUseRemote,
  onRetry,
}: WorkspaceSyncStatusProps) {
  if (status.status === 'conflict') {
    return (
      <section
        data-testid="workspace-sync-status"
        data-sync-status="conflict"
        role="group"
        aria-label="工作区布局同步"
        className={`${PANEL_CLASS} border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning-text)]`}
      >
        <p role="status" className="min-w-0 flex-1">{status.message}</p>
        <button type="button" className={BUTTON_CLASS} onClick={onKeepLocal}>
          保留本地布局
        </button>
        <button type="button" className={BUTTON_CLASS} onClick={onUseRemote}>
          采用服务端布局
        </button>
      </section>
    )
  }

  if (status.status === 'failed') {
    return (
      <section
        data-testid="workspace-sync-status"
        data-sync-status="failed"
        role="group"
        aria-label="工作区布局同步"
        className={`${PANEL_CLASS} border-[var(--error-border)] bg-[var(--error-bg)] text-[var(--error-text)]`}
      >
        {/* 非模态：一句状态 + 一个重试动作，不拦住继续改布局。 */}
        <p role="status" className="min-w-0 flex-1">
          {status.message}
          {' '}
          布局改动仍在本地，可以继续编辑。
        </p>
        {/*
          重试动作对两种失败都给：可重试的（网络/5xx）会成功，不可重试的（入参被拒）
          再按一次只会复现同一句原因——比让用户「改动永远落不了盘又没有出口」好。
        */}
        <button type="button" className={BUTTON_CLASS} onClick={onRetry}>
          重试保存
        </button>
      </section>
    )
  }

  // 其余状态一律不渲染（含 `unavailable` 的静默降级）。
  return null
}
