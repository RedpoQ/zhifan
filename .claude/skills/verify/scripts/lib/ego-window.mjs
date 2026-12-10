/**
 * ego lite 有没有**可见窗口**。这一层只回答一个问题：截图会不会有得可截。
 *
 * 为什么需要它（#528 实测）：ego lite 的进程在、`mojo.CitroLabs.egolite.*` 管道也在，
 * 但主窗口 `MainWindowHandle = 0`（应用从没显示过窗口）时，`Page.captureScreenshot`
 * 会一直不返回——14 个证据点全部 15s 超时、PNG 0 个，而断言全过。等价的正确状态是
 * 主进程带一个真实窗口（`MainWindowHandle != 0`），此时同一旅程 14/14 截图成功。
 *
 * 判据在这里是纯函数，读进程是 `probeEgoWindow()` 的事：`node --test` 能把判据与
 * 提示文案都钉住，不需要真的起一个 Windows 桌面。
 */

/** `Get-Process … | ConvertTo-Json` 的一条输出：有窗口的 ego 进程。没有就是空串。 */
export function parseWindowedEgoProcess(output) {
  const text = String(output ?? '').trim()
  if (!text) return null
  let parsed
  try {
    parsed = JSON.parse(text)
  } catch (error) {
    return null
  }
  // `Select-Object -First 1` 给一条时是对象，给多条时才是数组；两种都认。
  const one = Array.isArray(parsed) ? parsed[0] : parsed
  if (!one || typeof one !== 'object') return null
  const pid = Number(one.Id)
  if (!Number.isFinite(pid) || pid <= 0) return null
  return {
    pid,
    process: String(one.ProcessName ?? ''),
    title: String(one.MainWindowTitle ?? ''),
  }
}

/** 这次要用的前置检查命令：只挑 `MainWindowHandle != 0` 的 ego 进程。 */
export const EGO_WINDOW_QUERY =
  "Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'ego*' -and $_.MainWindowHandle -ne 0 } | Select-Object -First 1 Id,ProcessName,MainWindowTitle | ConvertTo-Json -Compress"

/** 跳过硬检查的出口。默认没有，设成 `1` 才生效。 */
export const ALLOW_HIDDEN_VALUES = ['1', 'true', 'yes', 'on']

export function allowHiddenFromEnv(raw) {
  if (raw === undefined || raw === null) return false
  return ALLOW_HIDDEN_VALUES.includes(String(raw).trim().toLowerCase())
}

/**
 * 探到的窗口状态该不该拦住这次 ego 运行。
 *
 * `known: false`（读不到：没有 pwsh、查询失败、超时）**不作判定**——不能因为探测
 * 不了就把一次本来能跑的运行判死。
 */
export function egoWindowVerdict({ probe, allowHidden = false } = {}) {
  if (!probe || probe.known === false) {
    return {
      ok: true,
      known: false,
      note: '读不到 ego lite 的窗口状态（探测不可用），按未知处理，不作判定',
    }
  }
  if (probe.windowed) {
    return {
      ok: true,
      known: true,
      note: `ego lite 有可见窗口：pid ${probe.windowed.pid}${probe.windowed.title ? `「${probe.windowed.title}」` : ''}`,
    }
  }
  if (allowHidden) {
    return {
      ok: true,
      known: true,
      allowedByOverride: true,
      note: 'ego lite 没有可见窗口，但设了 VERIFY_EGO_ALLOW_HIDDEN；截图很可能全部超时（#528）',
    }
  }
  return {
    ok: false,
    known: true,
    reason:
      'BLOCKED: ego lite 在运行，但没有任何 ego 进程带可见窗口（`MainWindowHandle = 0`）。' +
      '这种状态下 `Page.captureScreenshot` 会一直不返回：14 个证据点全部超时、PNG 0 个（#528 实测），' +
      '看起来就像应用坏了。把 ego lite 打开、让它的窗口保持可见（托盘里最小化也不行），再重跑同一命令。' +
      '确实要在无窗口状态下截图，设 `VERIFY_EGO_ALLOW_HIDDEN=1` 跳过这条前置检查。',
  }
}

/**
 * 跑一次窗口探测：`{ known, windowed }`。
 * 探测本身失败（没有 pwsh、超时、命令报错）只表示「未知」，不表示「没有窗口」。
 */
export async function probeEgoWindow({
  execFile,
  pwsh = process.env.VERIFY_PWSH ?? '/mnt/c/Program Files/PowerShell/7/pwsh.exe',
  timeout = 20_000,
} = {}) {
  const output = await new Promise((resolve) => {
    execFile(pwsh, ['-NoProfile', '-Command', EGO_WINDOW_QUERY], { timeout }, (error, stdout) =>
      resolve(error ? null : stdout),
    )
  })
  if (output === null) return { known: false, windowed: null }
  return { known: true, windowed: parseWindowedEgoProcess(output) }
}
