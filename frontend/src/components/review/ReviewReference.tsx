/**
 * 「参考」区：先独立回忆，提交后才出现入口，点「看参考」才展开。
 *
 * 事实边界（本轮只读核对过后端，不新增字段）：
 * - `review_session_prompts` 只有 `body` / `origin` / `origin_ref`
 *   （`backend/app/storage/migrations/m0006_review_sessions.py:122-137`），
 *   没有任何原文片段、摘要或答案列；`_suggestion()` 之类也不生成正文。
 * - 所以这里**不显示任何看起来像原文或答案的文本**：没有片段就说没有，
 *   只给出真实存在的出处（会话范围里的资料/单元标题）与「回到原文」链接。
 * - 会话范围是 `resource_section` 时才可能有阅读位置；其它范围（概念/笔记/
 *   能力/阶段）没有可回看的阅读位置，就照实说没有。
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { SURFACE_SECTION } from '@/components/ui/surface'
import type { ReviewPrompt, ReviewSession } from '@/lib/clients/review'
import { scopeContentRevision, sourceRef } from '@/lib/review/review-facts'

type Props = {
  session: ReviewSession
  prompt: ReviewPrompt
}

export function ReviewReference({ session, prompt }: Props) {
  const [open, setOpen] = useState(false)
  const source = sourceRef(session)
  const revision = scopeContentRevision(session)

  return (
    <section
      className={`${SURFACE_SECTION} space-y-3 px-5 py-5`}
      data-testid="review-reference"
      aria-label="参考（来源原文）"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-1">
          <h3 className="text-base font-semibold text-[var(--ink)]">参考</h3>
          <p className="text-xs leading-5 text-[var(--secondary)]">
            参考只指向来源原文，不是系统答案；没有可核对的原文时，这里不会用摘要或生成内容顶替。
            你已经提交了这一题的回忆，所以这里才出现参考入口。
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          aria-expanded={open}
          onClick={() => setOpen((current) => !current)}
        >
          {open ? '收起参考' : '看参考'}
        </Button>
      </div>

      {open ? (
        <div className="space-y-2 text-sm leading-6 text-[var(--ink)]" data-testid="review-reference-body">
          <p className="font-medium" data-testid="review-reference-status">
            当前没有可核对的原文：这条复习题没有关联原文片段。
          </p>
          <p className="text-[var(--secondary)]">
            复习会话只记录题目、提示、作答与反馈，没有保存原文片段；本页也不会用摘要或模型生成的内容顶替。
          </p>
          <p>
            这不是系统答案：参考只指向你能回看的来源。这条题目记录的出处是「{source.text}」。
            {source.href ? (
              <>
                {' '}
                <Link
                  className="underline decoration-[var(--border)] hover:text-[var(--primary)]"
                  to={source.href}
                >
                  回到原文
                </Link>
              </>
            ) : (
              ' 这个范围没有可回看的阅读位置。'
            )}
          </p>
          {revision ? (
            <p className="text-xs text-[var(--secondary)]">
              本次复习记录的内容修订：{revision}。原文页显示的是当前版本，可能已经更新。
            </p>
          ) : null}
          {prompt.originRef ? (
            <p className="text-xs text-[var(--secondary)]">
              题目来源标识：{prompt.originRef}（标识不是原文，也不代表有片段可核对）
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
