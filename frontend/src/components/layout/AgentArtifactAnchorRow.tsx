import { Button } from '@/components/ui/button'
import { agentSession } from '@/lib/agent/session-store'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

export type ArtifactAnchorRowProps = {
  threadId: string
  artifactId: string
  /** 本对话里的序号（从 1 起）：没有标题时它就是这一行的全部标签。 */
  index: number
  title?: string
  testId: string
  className?: string
}

/**
 * 右栏的图解锚点：**一行**一个入口，不内嵌任何 OpenUI 渲染。
 *
 * 「点哪张看哪张」只有一份实现——点一下经 `threadWorkbenchBridge.openArtifact`
 * 让中央「建模理解」定位到这一份工件并切到讲解视图。同一份工件重复点，写进去的
 * 还是同一个工件 ID，中央不会多出第二个视图。
 *
 * 不抢焦、不打断当前编辑；未读提醒只由用户这次点击清掉。右栏两处入口
 * （`AgentArtifactAnchors`、`ThreadCoachPane`）共用这一行，标签规则只有一份。
 */
export function ArtifactAnchorRow({
  threadId,
  artifactId,
  index,
  title,
  testId,
  className,
}: ArtifactAnchorRowProps) {
  const label = title ? `图解 ${index}：${title}` : `图解 ${index}`
  return (
    <Button
      type="button"
      variant="ghost"
      className={[
        'h-auto min-h-8 w-full justify-between gap-2 px-2 py-1 text-left text-xs',
        className ?? '',
      ]
        .filter(Boolean)
        .join(' ')}
      data-testid={testId}
      data-artifact-id={artifactId}
      aria-label={`在中央查看${label}`}
      title={title ? `${title} → 定位到中央` : '定位到中央'}
      onClick={() => {
        agentSession.markArtifactsViewed()
        threadWorkbenchBridge.openArtifact(threadId, artifactId)
      }}
    >
      <span className="min-w-0 truncate">{label}</span>
      <span className="shrink-0 text-[var(--muted)]">定位到中央 →</span>
    </Button>
  )
}
