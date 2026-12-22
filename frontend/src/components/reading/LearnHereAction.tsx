import { GraduationCap } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { studyThreadPath } from '@/lib/routes'

/**
 * 阅读视图的常驻主动作「在此处学习」（Issue #1185）。
 *
 * 只负责按钮状态机与跳转：点一次 = 一次显式动作，成功后落到 `/threads/:id`；
 * 失败时留在阅读视图，给出可读原因、重试入口和继续阅读的路径，并且**不**跳转。
 * 组织与线程复用都发生在 `onActivate` 里（`lib/study-thread/learn-here.ts`），
 * 这里不判断章节归属，也不猜线程是不是新建的。
 */
export type LearnHereActionProps = {
  /** 一次显式学习动作：返回要打开的线程 id；失败就抛出可读原因。 */
  onActivate: (signal: AbortSignal) => Promise<string>
  /** 进行中的文案：未组织资料是「正在组织教学…」，已组织资料是「正在打开学习线程…」。 */
  busyLabel: string
  /** 一屏只放一个主按钮：已经有主按钮的屏传 `secondary`。 */
  variant?: 'primary' | 'secondary'
}

type ActionState =
  | { status: 'idle' }
  | { status: 'busy' }
  | { status: 'error'; message: string }

export function LearnHereAction({
  onActivate,
  busyLabel,
  variant = 'primary',
}: LearnHereActionProps) {
  const navigate = useNavigate()
  const [state, setState] = useState<ActionState>({ status: 'idle' })
  const inFlight = useRef(false)
  const running = useRef<AbortController | null>(null)

  useEffect(() => () => running.current?.abort(), [])

  const activate = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    const controller = new AbortController()
    running.current = controller
    setState({ status: 'busy' })
    try {
      const threadId = await onActivate(controller.signal)
      if (controller.signal.aborted) return
      void navigate(studyThreadPath(threadId))
    } catch (reason) {
      if (controller.signal.aborted) return
      setState({
        status: 'error',
        message: reason instanceof Error ? reason.message : '「在此处学习」没有完成，请重试',
      })
    } finally {
      if (!controller.signal.aborted) {
        inFlight.current = false
        running.current = null
      }
    }
  }, [navigate, onActivate])

  if (state.status === 'error') {
    return (
      <div
        role="alert"
        data-testid="learn-here-error"
        className="min-w-0 space-y-2 rounded-card border border-[var(--error-border)] bg-[var(--error-bg)] p-3 text-left"
      >
        <p className="text-sm font-semibold text-[var(--error-text)]">「在此处学习」没有完成</p>
        <p className="break-words text-sm text-[var(--error-text)]">{state.message}</p>
        <p className="text-xs text-[var(--secondary)]">
          没有创建学习线程，你仍然停在原文的这一段，可以继续读下去。
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="secondary" onClick={() => void activate()}>
            重试
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => setState({ status: 'idle' })}
            data-testid="learn-here-continue-reading"
          >
            继续阅读原文
          </Button>
        </div>
      </div>
    )
  }

  return (
    <Button
      type="button"
      variant={variant}
      data-testid="learn-here"
      onClick={() => void activate()}
      disabled={state.status === 'busy'}
      aria-busy={state.status === 'busy'}
      title="组织这一处教学内容并进入学习线程；成功后回到当前章节"
      className="gap-2"
    >
      <GraduationCap className="h-4 w-4" aria-hidden="true" />
      {state.status === 'busy' ? busyLabel : '在此处学习'}
    </Button>
  )
}
