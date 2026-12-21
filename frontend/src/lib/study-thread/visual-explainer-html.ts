import { judgedVerdictAnswer } from '@/lib/verdict-labels'
import type { ReviewFeedback } from '@/lib/clients/review'
import type { ChallengeSubmission, StudyThreadBundle } from '@/lib/clients/study-threads'
import { mathBlockAt, readInlineMath } from '@/lib/math-formula'
import type { MathNode } from '@/lib/math-formula'

import { isModelFeedback } from './challenge-snapshot'
import { parseChallengeCorrection } from './challenge-correction'

export type VisualExplainerChallengeSnapshot = {
  promptBody: string | null
  submission: ChallengeSubmission | null
  feedback: ReviewFeedback | null
}

/**
 * A collapsed reference solution for the transfer question.
 *
 * It is passed in only when that question has been submitted: the page owns the
 * "is it answered" question, this builder must never decide it from the prompt
 * text (a locally-known solution must not leak into an unanswered export).
 */
export type VisualExplainerReferenceSolution = {
  label: string
  prompt: string
  body: string
}

function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

const MATH_SPACE_TEXT: Record<Extract<MathNode, { kind: 'space' }>['width'], string> = {
  thin: '\u2009',
  normal: '\u2005',
  quad: '\u2003',
}

function mathNodeToHtml(node: MathNode): string {
  switch (node.kind) {
    case 'row':
      return node.children.map(mathNodeToHtml).join('')
    case 'identifier':
      return `<span class="math-var">${escapeHtml(node.text)}</span>`
    case 'number':
    case 'upright':
      return escapeHtml(node.text)
    case 'symbol':
      return `<span class="math-op">${escapeHtml(node.text)}</span>`
    case 'space':
      return MATH_SPACE_TEXT[node.width]
    case 'line-break':
      return '<br />'
    case 'bold':
      return `<strong>${mathNodeToHtml(node.body)}</strong>`
    case 'frac':
      return `<span class="math-frac"><span class="math-num">${mathNodeToHtml(
        node.numerator,
      )}</span><span class="math-den">${mathNodeToHtml(node.denominator)}</span></span>`
    case 'sqrt':
      return `<span class="math-sqrt">${
        node.index
          ? `<span class="math-root-index">${mathNodeToHtml(node.index)}</span>`
          : ''
      }<span class="math-root-sign">√</span><span class="math-radicand">${mathNodeToHtml(
        node.radicand,
      )}</span></span>`
    case 'script':
      return `${mathNodeToHtml(node.base)}${node.sup ? `<sup>${mathNodeToHtml(node.sup)}</sup>` : ''}${
        node.sub ? `<sub>${mathNodeToHtml(node.sub)}</sub>` : ''
      }`
    case 'delimited':
      return `${node.open ? `<span>${escapeHtml(node.open)}</span>` : ''}${mathNodeToHtml(
        node.body,
      )}${node.close ? `<span>${escapeHtml(node.close)}</span>` : ''}`
    default: {
      const exhaustive: never = node
      return exhaustive
    }
  }
}

function inlineMathHtml(text: string): string {
  const parts: string[] = []
  let index = 0
  let plainStart = 0
  const flushPlain = (end: number) => {
    if (end <= plainStart) return
    parts.push(escapeHtml(text.slice(plainStart, end)).replaceAll('\n', '<br />'))
  }
  while (index < text.length) {
    const math = readInlineMath(text, index)
    if (!math) {
      index += 1
      continue
    }
    flushPlain(index)
    if (math.kind === 'math') {
      parts.push(`<span class="math-inline" role="math">${mathNodeToHtml(math.node)}</span>`)
    } else {
      parts.push(escapeHtml(math.literal).replaceAll('\n', '<br />'))
    }
    index = math.nextIndex
    plainStart = index
  }
  flushPlain(text.length)
  return parts.join('')
}

function paragraphs(text: string | null | undefined, emptyLabel: string): string {
  const clean = text?.trim()
  if (!clean) {
    return `<p class="muted">${escapeHtml(emptyLabel)}</p>`
  }
  const lines = clean.split(/\r?\n/)
  const html: string[] = []
  let paragraph: string[] = []
  const flushParagraph = () => {
    if (paragraph.length === 0) return
    html.push(`<p>${inlineMathHtml(paragraph.join('\n'))}</p>`)
    paragraph = []
  }
  let index = 0
  while (index < lines.length) {
    const line = lines[index]
    if (line.trim().length === 0) {
      flushParagraph()
      index += 1
      continue
    }
    const mathBlock = mathBlockAt(lines, index)
    if (mathBlock) {
      flushParagraph()
      if (mathBlock.node) {
        html.push(
          `<div class="math-block" role="math">${mathNodeToHtml(mathBlock.node)}</div>`,
        )
      } else {
        html.push(`<p>${inlineMathHtml(mathBlock.lines.join('\n'))}</p>`)
      }
      index = mathBlock.nextIndex
      continue
    }
    paragraph.push(line)
    index += 1
  }
  flushParagraph()
  return html.join('')
}

/**
 * Generates a self-contained, offline-safe single-page visual HTML explainer
 * following a Karpathy-style minimal explanatory structure:
 * 1. Core problem & breakpoint status
 * 2. Checkpoints side-by-side comparison (initial quote vs evidence)
 * 3. Current artifact draft
 * 4. Independent check (answer + hint fact + not_judged vs model commentary)
 */
export function buildStudyThreadExplainerHtml(
  bundle: StudyThreadBundle,
  challenge?: VisualExplainerChallengeSnapshot,
  reference?: VisualExplainerReferenceSolution | null,
): string {
  const { thread, artifactNoteState, checkpoints, schedule } = bundle
  const title = escapeHtml(thread.title || '学习线程图解复盘')
  const problem = escapeHtml(thread.problemStatement)
  const summary = thread.checkpointSummary ? escapeHtml(thread.checkpointSummary) : '尚未总结断点'
  const nextAction = thread.nextAction ? escapeHtml(thread.nextAction) : '暂未约定下一步'
  const dueText = schedule?.dueAt ? escapeHtml(schedule.dueAt.slice(0, 10)) : '未排期'

  const draftHtml =
    artifactNoteState.status === 'ready'
      ? paragraphs(artifactNoteState.note.bodyMarkdown, '作品草稿当前为空。')
      : `<p class="warn">当前作品草稿状态：${escapeHtml(artifactNoteState.status)}（历史经过仍完整保留）。</p>`

  const checkpointsHtml =
    checkpoints.length === 0
      ? '<p class="muted">还没有确认记录过的学习经过。</p>'
      : checkpoints
          .map(
            (cp) => `
          <div class="compare-row">
            <div class="compare-cell">
              <span class="tag">#${cp.sequence} 原话 / 断点</span>
              <p>${escapeHtml(cp.learnerQuote || cp.checkpointSummary || '（无原话记录）')}</p>
            </div>
            <div class="compare-cell accent">
              <span class="tag">依据 / 结论修正</span>
              <p>${escapeHtml(cp.evidenceQuote || cp.checkpointSummary || cp.nextAction || '已确认记录')}</p>
            </div>
          </div>`,
          )
          .join('')

  const activePrompt = challenge?.promptBody || bundle.activeChallenge?.promptBody || null
  const sub = challenge?.submission ?? null
  // Same ownership guard as the workspace (`challengeFacts`): commentary on a
  // different saved answer is never exported next to this one's text.
  const fb =
    sub && challenge?.feedback && isModelFeedback(sub, challenge.feedback)
      ? challenge.feedback
      : null
  const correction = fb ? parseChallengeCorrection(fb.body) : null
  // 绑定题的标准选项集与所选 key 都来自同一份保存下来的快照（`submission`），
  // 所以单页导出与中央校验区展示的选项不会各说各话。
  const choice = sub?.practiceChoice ?? null
  const selectedKeys = sub?.selectedOptionKeys ?? []
  const choiceMode =
    choice?.interactionMode === 'multiple_choice' ? '多选题（可多选）' : '单选题'
  const optionsHtml =
    choice && choice.options.length > 0
      ? `<div class="options">
          <span class="tag">本题选项 · ${choiceMode}（✓ 为本次选择）</span>
          <ul>
            ${choice.options
              .map((option) => {
                const picked = selectedKeys.includes(option.key)
                return `<li${picked ? ' class="picked"' : ''}><span class="mark">${
                  picked ? '✓' : '○'
                }</span> <span class="key">${escapeHtml(option.key)}.</span> ${escapeHtml(option.text)}</li>`
              })
              .join('')}
          </ul>
        </div>`
      : ''

  const challengeHtml = activePrompt || sub
    ? `
      <section class="card">
        <h2>4. 独立检验与诚实复盘</h2>
        ${activePrompt ? `<p class="prompt"><strong>检验题面：</strong>${escapeHtml(activePrompt)}</p>` : ''}
        ${
          sub
            ? `<div class="compare-row">
                <div class="compare-cell">
                  <span class="tag">你的作答（${
                    sub.hintState
                      ? sub.hintState.state === 'shown'
                        ? '作答前查看过提示'
                        : sub.hintState.state === 'unknown'
                          ? '提示状态未知（旧记录未保存提示字段）'
                          : '应用内未记录提示（不等于完全独立）'
                      : sub.hintUsed
                        ? '作答前查看过提示'
                        : '独立作答 · 未看提示'
                  }）</span>
                  ${optionsHtml}
                  ${paragraphs(sub.response.body, '')}
                </div>
                <div class="compare-cell ${fb ? 'accent' : ''}">
                  <span class="tag">正式判定 vs 模型点评</span>
                  <p><strong>正式判定：</strong>${escapeHtml(
                    sub.formalJudgement.source === 'not_judged'
                      ? '未判定（无冻结评分标准 · unverified）'
                      : `${judgedVerdictAnswer(sub.formalJudgement.result) ?? '未自动判定'}`,
                  )}</p>
                  ${
                    fb
                      ? correction
                        ? `<p><strong>错因：</strong>${escapeHtml(correction.cause)}</p>
                    <p><strong>纠正：</strong>${escapeHtml(correction.correction)}</p>
                    ${correction.approach ? `<p><strong>换一种讲法：</strong>${escapeHtml(correction.approach)}</p>` : ''}
                    ${correction.transfer ? `<p><strong>迁移题：</strong>${escapeHtml(correction.transfer.prompt)}</p>` : ''}`
                        : `<p><strong>模型点评：</strong>${escapeHtml(fb.body)}</p>`
                      : '<p class="muted">暂无模型点评。</p>'
                  }
                </div>
              </div>`
            : '<p class="muted">本题尚未提交独立作答。</p>'
        }
      </section>`
    : ''

  const referenceHtml = reference
    ? `
      <section class="card">
        <h2>5. 迁移题与参考解（已提交后可展开）</h2>
        <p class="prompt"><strong>迁移题面：</strong>${escapeHtml(reference.prompt)}</p>
        <details class="solution">
          <summary>${escapeHtml(reference.label)}</summary>
          ${paragraphs(reference.body, '')}
        </details>
      </section>`
    : ''

  // 行尾空白统一裁掉：导出文档是给人读/给 git 看的静态资源，尾随空格既无意义，
  // 又会让 `git diff --check` 在自动生成的 fixture 上报错。fixture 生成与校验共用这条规则
  // （见 `visual-explainer-html.fixture.test.ts`）。
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${title} · 单页可视化学习图解</title>
  <style>
    :root {
      color-scheme: light;
      --app-bg: #F7F5F0;
      --paper: #FBF9F5;
      --panel-bg: #FFFFFF;
      --ink: #1C1B18;
      --secondary: #59564E;
      --primary: #1F4B8F;
      --brand-blue-soft: #EBF1FA;
      --border: #E3DFD6;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 32px 20px 56px;
      background: var(--app-bg);
      color: var(--ink);
      font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", sans-serif;
      line-height: 1.65;
    }
    main { max-width: 880px; margin: 0 auto; display: grid; gap: 20px; }
    header, .card {
      background: var(--panel-bg);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 20px 24px;
    }
    header { background: var(--paper); }
    h1 { margin: 0 0 8px; font-size: 24px; line-height: 1.3; }
    h2 { margin: 0 0 12px; font-size: 16px; color: var(--primary); }
    p { margin: 0 0 10px; }
    p:last-child { margin-bottom: 0; }
    .meta { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; font-size: 12px; color: var(--secondary); }
    .pill { background: var(--brand-blue-soft); color: var(--primary); padding: 3px 10px; border-radius: 999px; font-weight: 600; }
    .flow { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; color: var(--secondary); margin: 4px 0; }
    .node { border: 1px solid var(--border); background: var(--paper); padding: 6px 12px; border-radius: 8px; color: var(--ink); font-weight: 500; }
    .compare-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin-bottom: 12px; }
    .compare-row:last-child { margin-bottom: 0; }
    .compare-cell { border: 1px solid var(--border); background: var(--paper); border-radius: 10px; padding: 12px 14px; }
    .compare-cell.accent { background: var(--brand-blue-soft); border-color: #C7D8F0; }
    .tag { display: inline-block; font-size: 11px; font-weight: 600; color: var(--primary); margin-bottom: 6px; }
    .muted { color: var(--secondary); font-size: 13px; }
    .warn { color: #92400E; background: #FEF3C7; padding: 10px 12px; border-radius: 8px; font-size: 13px; }
    .prompt { background: var(--paper); padding: 10px 12px; border-radius: 8px; border: 1px solid var(--border); margin-bottom: 12px; }
    .options { margin-bottom: 12px; }
    .options ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 6px; font-size: 13px; }
    .options li { border: 1px solid var(--border); border-radius: 8px; padding: 6px 10px; color: var(--secondary); }
    .options li.picked { border-color: var(--primary); background: var(--brand-blue-soft); color: var(--ink); font-weight: 600; }
    .options .mark { display: inline-block; width: 1.1em; color: var(--primary); }
    .solution { border: 1px solid var(--border); background: var(--paper); border-radius: 8px; padding: 10px 12px; }
    .solution summary { cursor: pointer; font-weight: 600; color: var(--primary); }
    .solution p { margin-top: 8px; }
    .math-var { font-style: italic; }
    .math-op { margin: 0 1px; }
    .math-inline { white-space: nowrap; }
    .math-block { margin: 10px 0; text-align: center; overflow-x: auto; font-size: 1.05em; }
    .math-frac { display: inline-flex; flex-direction: column; vertical-align: middle; margin: 0 2px; font-size: 0.92em; line-height: 1.15; }
    .math-num { border-bottom: 1px solid currentColor; padding: 0 2px; text-align: center; }
    .math-den { padding: 0 2px; text-align: center; }
    .math-sqrt { white-space: nowrap; }
    .math-root-index { font-size: 0.65em; vertical-align: super; }
    .math-radicand { border-top: 1px solid currentColor; padding: 0 2px; }
  </style>
</head>
<body>
  <main>
    <header>
      <h1>${title}</h1>
      <p>${problem}</p>
      <div class="meta">
        <span class="pill">断点：${summary}</span>
        <span class="pill">下一步：${nextAction}</span>
        <span class="pill">复查排期：${dueText}</span>
      </div>
    </header>

    <section class="card">
      <h2>1. 认知路径总览</h2>
      <div class="flow">
        <span class="node">卡点问题</span>
        <span>→</span>
        <span class="node">正反对照纠偏（${checkpoints.length} 条）</span>
        <span>→</span>
        <span class="node">作品草稿（rev.${artifactNoteState.status === 'ready' ? artifactNoteState.note.revision : '-'}）</span>
        <span>→</span>
        <span class="node">独立验证</span>
      </div>
    </section>

    <section class="card">
      <h2>2. 关键纠偏对比（原话 vs 依据）</h2>
      ${checkpointsHtml}
    </section>

    <section class="card">
      <h2>3. 当前作品草稿</h2>
      ${draftHtml}
    </section>

    ${challengeHtml}
    ${referenceHtml}
  </main>
</body>
</html>`.replace(/[ \t]+$/gm, '')
}
