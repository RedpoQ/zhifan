import { useEffect, useRef, useState } from 'react'
import { Send, Square } from 'lucide-react'
import { useLocation } from 'react-router-dom'

import { AgentTranscript } from '@/components/layout/AgentTranscript'
import { LearningContextSection } from '@/components/layout/AgentLearningContext'
import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { agentSession, type AgentDetachReason } from '@/lib/agent/session-store'
import { useAgentSession } from '@/lib/agent/use-agent-session'
import { TERMINAL_RUN_STATES, type TeachingMode } from '@/lib/clients/agent'
import { currentShellRouteFamily } from '@/lib/chrome/shell-route'
import { getChromeLayout } from '@/lib/chrome/layout-preferences'
import { cn } from '@/lib/utils'

const SUGGESTED_PROMPTS: Record<TeachingMode, readonly { label: string; prompt: string }[]> = {
  guided: [
    { label: '先诊再讲', prompt: '先出一道小问题诊断我对当前内容的理解，再按我的回答讲解。' },
    { label: '查漏补缺', prompt: '结合我最近的学习记录，挑一个最容易混淆的点考考我。' },
  ],
  direct_answer: [
    { label: '核心拆解', prompt: '用清晰的结构和一个具体例子，直接拆解当前的核心概念。' },
    { label: '对比区分', prompt: '对比这部分最容易混淆的两个概念，并列出适用条件。' },
  ],
  independent_practice: [
    { label: '出一道选择题', prompt: '围绕当前资料出一道交互选择题考我，先不要给答案。' },
    { label: '出一道简答题', prompt: '围绕当前要点出一道独立作答练习，我答完后再点评。' },
  ],
}

/** 线程里的建议：教练只谈当前草稿/资料，或出迁移题且不提前泄题。 */
const THREAD_SUGGESTED_PROMPTS: Record<TeachingMode, readonly { label: string; prompt: string }[]> = {
  guided: [
    { label: '请看我的草稿', prompt: '请看我当前的作品草稿，指出最关键的表达漏洞或证据边界问题，并告诉我先改哪一处。' },
    { label: '给我看个反例', prompt: '给我看一个具体的反例或边界情况，帮我分辨哪里容易混淆。' },
  ],
  direct_answer: [
    { label: '直接拆解卡点', prompt: '请结合我当前的线程问题和草稿，用步骤和正反边界直接拆解核心机理。' },
    { label: '生成图解对比卡', prompt: '请把当前问题的核心边界整理成一张互动图解卡，包含正反对比、推理步骤和 1 道检验题。' },
  ],
  independent_practice: [
    { label: '让我自己试讲', prompt: '先别给参考解，让我按现在的理解试讲一遍，你帮我听哪一步断了。' },
    { label: '考我一道迁移题', prompt: '保持核心规则不变但换一个新条件考我，先不要提前泄题答案。' },
  ],
}

/**
 * 输入区与发送生命周期：草稿、发送、停止、建议词，以及对话的恢复/挂卸载上报。
 * **不持任何生命周期**：状态全在 `lib/agent/session-store`，本组件只订阅并调用它。
 *
 * 卸载不是“关闭面板”：外层换成设置布局时也会卸载，那时 run 必须继续被跟踪。
 * 所以卸载清理只上报“我因为什么不在了”，由 store 决定是否保留：
 * - 外壳已切到设置族 → `'navigation'`：保留草稿、继续轮询；
 * - 其它（用户点关闭 / Esc / 卸载整棵应用）→ `'panel-closed'`：既有契约 W-1，
 *   停止轮询、中止在途 `createRun` 并丢弃它的结果。
 */
export function AgentComposer({ focusToken = 0 }: { focusToken?: number }) {
  const location = useLocation()
  // 本组件只取一份快照；标题行、消息区与笔记区各自订阅同一条通道，不重复订阅。
  const { sending, run: snapshot, teachingMode, context } = useAgentSession()
  const inThread = Boolean(context.selection.studyThreadId)
  /**
   * 输入框的即时值：**本地状态驱动渲染**，同时写进 store 的持久单元。
   *
   * 为什么不用 store → 渲染：外部订阅的通知在 jsdom + `act` 下偶尔晚一帧，那一帧
   * 里发送键还是 `disabled`，“输入后立即点发送”就丢一次提交（实测可复现）。
   * 为什么不用 store 作为唯一值：面板会因导航卸载，输入值必须活过卸载。
   * 两者靠“写入只有一个入口（本组件的 onChange）”+ 发送成功后清空两者来保持一致。
   */
  const [draft, setDraft] = useState(() => agentSession.getDraft())
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const lastFocusedTokenRef = useRef(0)

  useEffect(() => {
    // 打开面板/请求聚焦时把焦点交给输入框；滚动落底由消息区自己负责。
    if (focusToken === 0 || focusToken === lastFocusedTokenRef.current) return
    lastFocusedTokenRef.current = focusToken
    inputRef.current?.focus()
  }, [focusToken])

  async function submit() {
    const accepted = await agentSession.send(draft)
    if (!accepted) return
    // 发出去的那一条不再留在输入框：本地与持久单元一起清空（旧行为）。
    setDraft('')
    agentSession.setDraft('')
  }

  useEffect(() => {
    // 恢复上次对话一次（StrictMode 双执行由 store 的幂等保证）；线程页由
    // StudyThreadPage 的 bindStudyThread 决定恢复哪条对话。
    if (!location.pathname.startsWith('/threads/')) {
      void agentSession.recover()
    }
    return () => {
      const reason: AgentDetachReason =
        currentShellRouteFamily() === 'settings'
          ? 'navigation'
          : getChromeLayout().agentOpen
            ? 'crash'
            : 'panel-closed'
      agentSession.detach(reason)
    }
  }, [location.pathname])

  // 轮询只在当前 run 未到终态时进行；一条 run 结束前不允许再发一条，
  // 否则前一条就再也看不见、也无法从 UI 取消。
  const runActive = snapshot !== null && !TERMINAL_RUN_STATES.has(snapshot.state)

  const canSend = !(
    sending ||
    runActive ||
    !draft.trim() ||
    context.loading ||
    context.stale ||
    Boolean(context.error)
  )
  const canStop = Boolean(snapshot && !TERMINAL_RUN_STATES.has(snapshot.state))

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <LearningContextSection />
      <AgentTranscript focusToken={focusToken} />
      <form
        className="shrink-0 space-y-2 border-t border-[var(--border)] p-3"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        {!draft.trim() && !runActive && !sending ? (
          <div data-testid="agent-suggested-prompts" className="flex flex-wrap gap-2">
            {(inThread ? THREAD_SUGGESTED_PROMPTS : SUGGESTED_PROMPTS)[teachingMode].map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => {
                  setDraft(chip.prompt)
                  agentSession.setDraft(chip.prompt)
                }}
                className="rounded-full border border-[var(--border)] bg-[var(--surface-soft)] px-3 py-1 text-xs text-[var(--secondary)] transition-colors hover:border-[var(--primary)] hover:bg-[var(--surface-container-low)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                {chip.label}
              </button>
            ))}
          </div>
        ) : null}
        <label className="sr-only" htmlFor="agent-input">给教练的消息</label>
        <textarea
          id="agent-input"
          ref={inputRef}
          value={draft}
          aria-keyshortcuts="Control+Enter Meta+Enter"
          onChange={(event) => {
            const next = event.target.value
            setDraft(next)
            agentSession.setDraft(next)
          }}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              (event.ctrlKey || event.metaKey) &&
              !event.nativeEvent.isComposing &&
              event.nativeEvent.keyCode !== 229
            ) {
              event.preventDefault()
              if (canSend) {
                void submit()
              }
            }
          }}
          rows={3}
          placeholder="向教练提问…"
          className="w-full resize-none rounded-card border border-[var(--field-border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)] placeholder:text-[var(--secondary)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            type="submit"
            className="px-3"
            disabled={!canSend}
          >
            <Icon icon={Send} />{sending ? '发送中…' : '发送'}
          </Button>
          <Button
            type="button"
            variant="secondary"
            className={cn(
              'px-3',
              canStop && 'border-[var(--error-border)] text-[var(--error-text)] hover:bg-[var(--error-bg)]',
            )}
            onClick={() => void agentSession.stop()}
            disabled={!canStop}
          >
            <Icon icon={Square} iconClassName="fill-current" />停止
          </Button>
          {/* 与设计 A 的底栏一致：草稿只在本次工作台会话内保留，不落盘、不跨会话。 */}
          <span className="ml-auto text-xs text-[var(--secondary)]" data-testid="agent-session-note">仅本次工作台会话</span>
        </div>
        {runActive ? (
          <p role="status" data-testid="agent-run-active-notice" className="text-xs leading-5 text-[var(--secondary)]">
            教练还在回复上一条：等它完成，或先点“停止”再发送。
          </p>
        ) : null}
        {context.stale ? (
          <p role="status" data-testid="agent-send-blocked" className="text-xs leading-5 text-[var(--secondary)]">
            学习上下文已更新，先确认上面的发送预览再发送。
          </p>
        ) : null}
      </form>
    </div>
  )
}