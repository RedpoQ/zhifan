import type { BackendStatus } from '@/lib/desktop-api'

/**
 * 桌面启动状态的唯一派生点：把 Rust `get_backend_status` 的事实与本次启动的
 * 时间事实映射为用户可见的 initializing / ready / error。
 *
 * 组件与测试都只读这里的结果，不各自实现一套判断。
 */

/**
 * 慢启动提示阈值。
 *
 * 依据：本机 Windows 上用新建的 backend/.venv（Python 3.12.0，FastAPI 0.162.0，
 * uvicorn 0.54.0）冷启动（进程创建 → `GET /health` 返回成功）实测 3 次：
 * 3.30s（venv 首次运行，含磁盘/杀毒扫描）/ 1.09s / 1.09s，未加 `--reload`。
 * Tauri 窗口先于后端进程显示，首屏到就绪还会多出窗口显示与首轮轮询的约 1-2s。
 * 取 8s（约为首次冷启动实测值的 2.4 倍）作为阈值：正常冷/热启动不会闪现 slow
 * 提示，明显更慢时才如实告知用户仍在准备，不伪造进度。
 */
export const SLOW_THRESHOLD_MS = 8000
/** 超过该时长仍未就绪则判为失败；约为首次冷启动实测值的 4.5 倍，避免误报。 */
export const START_TIMEOUT_MS = 15000
/** 稳态兜底轮询间隔（ms）。 */
export const POLL_INTERVAL_MS = 2000
/** 150ms 内就绪不闪启动动画，超过后再淡入启动页。 */
export const STARTUP_REVEAL_DELAY_MS = 150
/** 就绪后从启动页轻淡出到工作台的时长（ms）。 */
export const STARTUP_EXIT_DURATION_MS = 150
/** 冷启动前段快退避轮询序列：快速捕捉已就绪后端，之后回落到稳态 2000ms。 */
export const POLL_BACKOFF_SCHEDULE_MS = [200, 400, 800, 1600, POLL_INTERVAL_MS] as const

/** 根据第几次后续轮询（从 0 开始）返回退避等待时长（ms）。 */
export function nextPollDelayMs(pollIndex: number): number {
  const clamped = Math.min(Math.max(0, Math.floor(pollIndex)), POLL_BACKOFF_SCHEDULE_MS.length - 1)
  return POLL_BACKOFF_SCHEDULE_MS[clamped]
}

/** 启动失败的可执行原因；原始错误文本仍保留在诊断层。 */
export type StartupFailureReason = 'port-conflict' | 'backend-unavailable' | 'incompatible-service'

/** 不是后端状态推出的失败：状态读取失败、启动命令失败。 */
export type StartupGateFailure = 'read' | 'start'

export interface StartupView {
  phase: 'initializing' | 'ready' | 'error'
  slow: boolean
  title: string
  message: string
  reason?: StartupFailureReason
}

const PREPARING_VIEW: StartupView = {
  phase: 'initializing',
  slow: false,
  title: '正在打开知返…',
  message: '正在准备本地学习空间…',
}

const SLOW_VIEW: StartupView = {
  ...PREPARING_VIEW,
  slow: true,
  message: '本地服务启动较慢，仍在准备中…',
}

const READY_VIEW: StartupView = {
  phase: 'ready',
  slow: false,
  title: '知返已就绪',
  message: '本地服务已准备完成。',
}

const FAILURE_TITLES: Record<StartupFailureReason, string> = {
  'port-conflict': '本地服务端口被占用',
  'incompatible-service': '端口被其他服务占用',
  'backend-unavailable': '本地服务未能启动',
}

const FAILURE_MESSAGES: Record<StartupFailureReason, string> = {
  'port-conflict': '关闭占用该端口的程序后重试，或查看诊断信息排查端口冲突。',
  'backend-unavailable': '请重试启动本地服务；若持续失败，可查看或复制诊断信息。',
  'incompatible-service': '该端口已有其他程序响应，请关闭该程序后再重试。',
}

const GATE_FAILURE_MESSAGES: Record<StartupGateFailure, string> = {
  read: '无法读取本地服务状态，请重试或查看诊断信息。',
  start: '无法启动本地服务，请重试或查看诊断信息。',
}

const START_TIMEOUT_MESSAGE = '本地服务启动超时，请重试或查看诊断信息。'

/**
 * 只依据后端状态合同里的字段归类失败原因，原始错误文本留给诊断层：
 * - 健康探测收到响应但校验失败：端口上响应的不是健康的知返服务；
 * - 错误信息表明端口被占用：端口冲突；
 * - 其余（进程无法创建、已退出、状态读取失败、超时）：后端无法启动。
 *
 * last_health_error 的实际文本来自 lib.rs validate_backend_health_response：
 * 非 2xx、坏 JSON、缺字段、status 非 ok、service 不匹配。
 */
const INCOMPATIBLE_HEALTH_ERROR =
  /returned non-success status|health endpoint returned HTTP|health endpoint returned invalid JSON|health endpoint reported status|health endpoint identified service|health JSON is missing string field/i

function classifyFailure(status: BackendStatus | null): StartupFailureReason {
  if (!status) return 'backend-unavailable'
  if (status.last_health_error && INCOMPATIBLE_HEALTH_ERROR.test(status.last_health_error)) {
    return 'incompatible-service'
  }
  const errorText = [status.last_error, status.message].filter(Boolean).join(' ')
  if (/already in use|10048|eaddrinuse/i.test(errorText) || /端口.*占用/.test(errorText)) {
    return 'port-conflict'
  }
  return 'backend-unavailable'
}

export interface StartupFacts {
  status: BackendStatus | null
  slow: boolean
  timedOut: boolean
  failure: StartupGateFailure | null
}

export function deriveStartupView({ status, slow, timedOut, failure }: StartupFacts): StartupView {
  // 后端先就绪时就进入，即使本轮已经超时：不在服务可用时把人挡在外面。
  if (status?.running && status.healthy) return READY_VIEW

  if (failure === 'read') {
    return {
      phase: 'error',
      slow: false,
      title: '无法读取本地服务状态',
      message: GATE_FAILURE_MESSAGES.read,
      reason: 'backend-unavailable',
    }
  }
  if (failure === 'start') {
    const reason = classifyFailure(status)
    return {
      phase: 'error',
      slow: false,
      title: FAILURE_TITLES[reason],
      message: GATE_FAILURE_MESSAGES.start,
      reason,
    }
  }
  if (timedOut) {
    const reason = classifyFailure(status)
    return {
      phase: 'error',
      slow: false,
      title: '本地服务启动超时',
      message: START_TIMEOUT_MESSAGE,
      reason,
    }
  }
  if (status?.status === 'error') {
    const reason = classifyFailure(status)
    return {
      phase: 'error',
      slow: false,
      title: FAILURE_TITLES[reason],
      message: FAILURE_MESSAGES[reason],
      reason,
    }
  }

  return slow ? SLOW_VIEW : PREPARING_VIEW
}

/**
 * 格式化启动诊断信息纯文本，供「复制诊断信息」按钮使用。
 */
export function formatStartupDiagnostics(
  status: BackendStatus | null,
  view: StartupView,
): string {
  const lines: string[] = [
    `标题: ${view.title}`,
    `阶段: ${view.phase}`,
    ...(view.reason ? [`原因分类: ${view.reason}`] : []),
    `本地服务状态: ${status?.status ?? '未知'}`,
    `健康检查: ${status ? (status.healthy ? '通过' : '未通过') : '未知'}`,
    `端口: ${status?.port ?? '未知'}`,
    `最近错误: ${status?.last_error ?? status?.last_health_error ?? status?.message ?? '暂无'}`,
  ]
  const logs = status?.recent_logs?.slice(0, 50) ?? []
  lines.push('最近日志:')
  if (logs.length > 0) {
    lines.push(...logs)
  } else {
    lines.push('暂无日志')
  }
  return lines.join('\n')
}
