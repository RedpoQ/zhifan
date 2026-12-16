/**
 * 讲解降级说明：服务端把请求的演示形态降级为文字/步骤时，在两种讲解展示里
 * 用同一段提示说清“现在看到的是降级后的可读内容”，不把降级结果伪装成正常演示。
 */

export function ExplainerDegradedNotice({
  reason,
  testId,
}: {
  reason: string | null
  testId: string
}) {
  if (!reason) return null
  return (
    <p
      role="status"
      data-testid={testId}
      data-degraded-reason={reason}
      className="mt-2 border-l-2 border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--secondary)]"
    >
      这次演示形态没能完整渲染，已降级为可读内容；可以重新生成再试。
    </p>
  )
}
