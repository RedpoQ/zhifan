/**
 * catalog 组件的渲染实现。
 *
 * 安全约定（A30）：
 * - 所有属性都作为 React 文本节点渲染：没有 `dangerouslySetInnerHTML`，不解析
 *   HTML/链接/数学，因此模型内容无法注入标记或触发导航；
 * - 没有 `eval`/`new Function`，没有任何“执行描述”的入口；
 * - 组件只能通过 `handlers` 发起宿主动作，也可以持有临时界面状态，不能发请求。
 *
 * 交互约定（A21）：只有 `shortAnswer` / `choice` 的“提交”按钮会走 `handlers.submit`；
 * 展开提示、拖动参数、切换示例、输入草稿、选择选项都只走 `handlers.local`。
 */

import { verdictWordingOf } from '@/lib/verdict-labels'
import { useState, type ReactNode } from 'react'

import { MarkdownText } from '@/components/ui/markdown-text'
import { ZoomLightbox, ZoomTriggerButton } from '@/components/ui/zoom-lightbox'

import { MicroBlank, StepCard } from './local-learning'

import type { OpenUIAnswer, OpenUILocalAction } from '@/lib/workspace/openui/actions'
import type { OpenUIResultStatus } from '@/lib/workspace/openui/catalog'
import type { OpenUIPracticeChoice } from '@/lib/workspace/openui/practice'
import {
  boundSliderReading,
  sliderReading,
  type OpenUIInteractiveState,
} from '@/lib/workspace/openui/state'
import { activeTraceStep, layoutDiagram, plotGeometry } from '@/lib/workspace/openui/visuals'
import type { OpenUIDocumentNode, OpenUINormalizedNode } from '@/lib/workspace/openui/validate'

export type OpenUIBlockHandlers = {
  local: (action: OpenUILocalAction) => void
  submit: (componentId: string, answer: OpenUIAnswer) => void
}

export interface OpenUIBlockProps {
  node: OpenUIDocumentNode
  state: OpenUIInteractiveState
  /**
   * 该组件适用的已验证选项绑定（未绑定/不适用时是 `null`）。有绑定时，选项文本
   * 来自绑定而不是文档属性，提交也以题目 key 为准。
   */
  practice?: OpenUIPracticeChoice | null
  /** 整份文档的节点：`bindSliderId` 要在这个范围内解析。 */
  documentNodes: OpenUIDocumentNode[]
  handlers: OpenUIBlockHandlers
  readOnly?: boolean
  /** 契约的条件禁用：只挡输入，不改变内容与只读语义。 */
  disabled?: boolean
}

function textProp(node: OpenUINormalizedNode, key: string): string | null {
  const value = node.props[key]
  return typeof value === 'string' && value.trim().length > 0 ? value : null
}

function numberProp(node: OpenUINormalizedNode, key: string): number | null {
  const value = node.props[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function listProp(node: OpenUINormalizedNode, key: string): string[] {
  const value = node.props[key]
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function examplesProp(node: OpenUINormalizedNode, key: string): { label: string; value: number }[] {
  const value = node.props[key]
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    if (typeof entry !== 'object' || entry === null) return []
    const candidate = entry as { label?: unknown; value?: unknown }
    if (typeof candidate.label !== 'string' || typeof candidate.value !== 'number') return []
    return [{ label: candidate.label, value: candidate.value }]
  })
}

function rowsProp(
  node: OpenUINormalizedNode,
  key: string,
): { label?: string; left: string; right: string }[] {
  const value = node.props[key]
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    if (typeof entry !== 'object' || entry === null) return []
    const candidate = entry as { label?: unknown; left?: unknown; right?: unknown }
    if (typeof candidate.left !== 'string' || typeof candidate.right !== 'string') return []
    return [
      {
        ...(typeof candidate.label === 'string' ? { label: candidate.label } : {}),
        left: candidate.left,
        right: candidate.right,
      },
    ]
  })
}

function statusProp(node: OpenUINormalizedNode): OpenUIResultStatus | null {
  const value = node.props.status
  if (value === 'correct' || value === 'partial' || value === 'wrong' || value === 'unknown') {
    return value
  }
  return null
}

/** 统一的外壳，保证每块都有稳定锚点与可读标题。 */
function Block({
  node,
  title,
  action,
  children,
}: {
  node: OpenUIDocumentNode
  title?: string | null
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section
      data-testid={`openui-block-${node.id}`}
      data-component={node.component}
      aria-label={title ?? undefined}
      className="rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] p-3"
    >
      {title || action ? (
        <div className="mb-2 flex items-center justify-between gap-2">
          {title ? <h3 className="min-w-0 text-sm font-semibold text-[var(--ink)]">{title}</h3> : <span />}
          {action}
        </div>
      ) : null}
      {children}
    </section>
  )
}

export function OpenUIBlock({
  node,
  state,
  practice,
  handlers,
  documentNodes,
  readOnly = false,
  disabled = false,
}: OpenUIBlockProps) {
  if (node.component === 'unsupported') {
    return (
      <Block node={node} title="暂不支持的组件">
        <p className="text-sm text-[var(--secondary)]" data-testid="openui-unsupported">
          {node.requested
            ? `这份交互内容请求了组件「${node.requested}」，当前版本没有渲染它。`
            : '这份交互内容包含一个无法识别的组件。'}
          其它内容不受影响。
        </p>
      </Block>
    )
  }

  switch (node.component) {
    case 'markdown':
      return <MarkdownBlock node={node} />
    case 'steps':
      return <StepsBlock node={node} />
    case 'stepCard': {
      const steps = listProp(node, 'steps')
      return (
        <Block node={node} title={textProp(node, 'title')}>
          <StepCard count={steps.length}>
            {(index) => <p className="whitespace-pre-wrap break-words text-sm">{steps[index]}</p>}
          </StepCard>
        </Block>
      )
    }
    case 'microBlank': {
      const prompt = textProp(node, 'prompt')
      return prompt && (
        <Block node={node}>
          <MicroBlank prompt={prompt} answers={listProp(node, 'answers')} />
        </Block>
      )
    }
    case 'comparison':
      return <ComparisonBlock node={node} />
    case 'slider':
      return (
        <SliderBlock
          node={node}
          state={state}
          handlers={handlers}
          readOnly={readOnly}
          disabled={disabled}
        />
      )
    case 'hint':
      return (
        <HintBlock
          node={node}
          state={state}
          handlers={handlers}
          readOnly={readOnly}
          disabled={disabled}
        />
      )
    case 'shortAnswer':
      return (
        <ShortAnswerBlock
          node={node}
          state={state}
          handlers={handlers}
          readOnly={readOnly}
          disabled={disabled}
        />
      )
    case 'choice':
      return (
        <ChoiceBlock
          node={node}
          state={state}
          practice={practice ?? null}
          handlers={handlers}
          readOnly={readOnly}
          disabled={disabled}
        />
      )
    case 'result':
      return <ResultBlock node={node} />
    case 'diagram':
      return <DiagramBlock node={node} />
    case 'codeTrace':
      return <CodeTraceBlock node={node} state={state} documentNodes={documentNodes} />
    case 'plot':
      return <PlotBlock node={node} state={state} documentNodes={documentNodes} />
  }
}

// ---------------------------------------------------------------------------
// display
// ---------------------------------------------------------------------------

/**
 * 说明文字：复用共享的只读 Markdown 渲染（段落、列表、行内加粗与行内代码），
 * **不解析 HTML 或链接**，因此模型写的 `http://…` 只会显示为文本。
 */
function MarkdownBlock({ node }: { node: OpenUINormalizedNode }) {
  const text = textProp(node, 'text') ?? ''

  return (
    <Block node={node}>
      <MarkdownText text={text} />
    </Block>
  )
}

function StepsBlock({ node }: { node: OpenUINormalizedNode }) {
  const title = textProp(node, 'title')
  const steps = listProp(node, 'steps')

  return (
    <Block node={node} title={title ?? '分步解释'}>
      <ol className="list-decimal space-y-1 pl-5 text-sm leading-7 text-[var(--ink)]">
        {steps.map((step, index) => (
          <li key={index} className="break-words">
            {step}
          </li>
        ))}
      </ol>
    </Block>
  )
}

function ComparisonBlock({ node }: { node: OpenUINormalizedNode }) {
  const title = textProp(node, 'title') ?? '概念对比'
  const leftLabel = textProp(node, 'leftLabel') ?? '左'
  const rightLabel = textProp(node, 'rightLabel') ?? '右'
  const rows = rowsProp(node, 'rows')

  return (
    <Block node={node} title={title}>
      <table className="w-full table-fixed border-collapse text-sm">
        <thead>
          <tr className="text-left text-[var(--secondary)]">
            <th scope="col" className="w-1/4 border-b border-[var(--border)] py-1 pr-2 font-medium">
              项目
            </th>
            <th scope="col" className="w-[37.5%] border-b border-[var(--border)] py-1 pr-2 font-medium">
              {leftLabel}
            </th>
            <th scope="col" className="w-[37.5%] border-b border-[var(--border)] py-1 font-medium">
              {rightLabel}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index} className="align-top">
              <th scope="row" className="border-b border-[var(--border)] py-1 pr-2 text-left font-normal text-[var(--secondary)]">
                {row.label ?? `对比 ${index + 1}`}
              </th>
              <td className="break-words border-b border-[var(--border)] py-1 pr-2 text-[var(--ink)]">
                {row.left}
              </td>
              <td className="break-words border-b border-[var(--border)] py-1 text-[var(--ink)]">
                {row.right}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Block>
  )
}

function ResultBlock({ node }: { node: OpenUINormalizedNode }) {
  const status = statusProp(node)
  const title = textProp(node, 'title')
  const detail = textProp(node, 'detail')

  return (
    <Block node={node} title={title ?? '结果反馈'}>
      {status ? (
        <p className="text-sm font-semibold text-[var(--ink)]" data-testid="openui-result-status" data-state={status}>
          {verdictWordingOf(status)[status === 'unknown' ? 'answer' : 'label']}
        </p>
      ) : null}
      {detail ? (
        <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-7 text-[var(--secondary)]">
          {detail}
        </p>
      ) : null}
      <p className="mt-2 text-xs text-[var(--secondary)]">
        这里只是反馈展示，不构成本轮掌握证据。
      </p>
    </Block>
  )
}

// ---------------------------------------------------------------------------
// v2 图形（后端不生成、不解析 SVG；这里只把结构化数据画出来）
// ---------------------------------------------------------------------------

type OpenUIRecord = Record<string, string | number>

function recordsProp(node: OpenUINormalizedNode, key: string): OpenUIRecord[] {
  const entries = node.props[key]
  if (!Array.isArray(entries)) return []
  return entries.flatMap((entry) => {
    if (typeof entry !== 'object' || entry === null) return []
    const record = entry as OpenUIRecord
    const wellFormed = Object.values(record).every(
      (value) => typeof value === 'string' || typeof value === 'number',
    )
    return wellFormed ? [record] : []
  })
}

function recordText(record: OpenUIRecord, key: string): string | null {
  const value = record[key]
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null
}

function recordNumber(record: OpenUIRecord, key: string): number | null {
  const value = record[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function clipLabel(value: string, max: number): string {
  const trimmed = value.trim()
  return trimmed.length > max ? `${trimmed.slice(0, Math.max(max - 1, 1))}…` : trimmed
}

function formatNumber(value: number): string {
  if (Number.isInteger(value)) return String(value)
  return String(Math.round(value * 100) / 100)
}

function DiagramSvg({
  title,
  markerId,
  layout,
  expanded = false,
}: {
  title: string
  markerId: string
  layout: ReturnType<typeof layoutDiagram>
  expanded?: boolean
}) {
  const edgeLimit = expanded ? 40 : 12
  const boxLimit = expanded ? 40 : 12
  return (
    <svg
      role="img"
      aria-label={title}
      viewBox={`0 0 ${layout.width} ${layout.height}`}
      className={expanded ? 'mx-auto block h-auto w-full max-w-4xl' : 'mx-auto block h-auto w-full max-w-[26rem]'}
      data-testid={expanded ? 'openui-diagram-expanded' : 'openui-diagram'}
    >
      <defs>
        <marker
          id={markerId}
          viewBox="0 0 8 8"
          refX="7"
          refY="4"
          markerWidth="6"
          markerHeight="6"
          orient="auto-start-reverse"
        >
          <path d="M 0 0 L 8 4 L 0 8 z" fill="var(--secondary)" />
        </marker>
      </defs>
      {layout.edges.map((edge, index) => (
        <path
          key={`edge-${index}`}
          d={edge.path}
          fill="none"
          stroke="var(--secondary)"
          strokeWidth={1.2}
          markerEnd={`url(#${markerId})`}
        />
      ))}
      {layout.edges.map((edge, index) =>
        edge.label ? (
          <text
            key={`edge-label-${index}`}
            x={edge.labelAt.x}
            y={edge.labelAt.y}
            textAnchor="middle"
            dominantBaseline="middle"
            fontSize={9}
            fill="var(--secondary)"
          >
            <title>{edge.label}</title>
            {clipLabel(edge.label, edgeLimit)}
          </text>
        ) : null,
      )}
      {layout.boxes.map((box) => (
        <g key={box.id}>
          <title>{box.label}</title>
          <rect
            x={box.x}
            y={box.y}
            width={box.width}
            height={box.height}
            rx={8}
            fill="var(--surface-soft)"
            stroke="var(--border)"
          />
          <text
            x={box.x + box.width / 2}
            y={box.y + box.height / 2}
            textAnchor="middle"
            dominantBaseline="middle"
            fontSize={11}
            fill="var(--ink)"
          >
            {clipLabel(box.label, boxLimit)}
          </text>
        </g>
      ))}
    </svg>
  )
}

function DiagramBlock({ node }: { node: OpenUINormalizedNode }) {
  const [zoomOpen, setZoomOpen] = useState(false)
  const title = textProp(node, 'title') ?? '结构图'
  const inputs = recordsProp(node, 'nodes').flatMap((record) => {
    const id = recordText(record, 'id')
    const label = recordText(record, 'label')
    if (!id || !label) return []
    const group = recordText(record, 'group')
    return [{ id, label, ...(group ? { group } : {}) }]
  })
  const edgeInputs = recordsProp(node, 'edges').flatMap((record) => {
    const from = recordText(record, 'from')
    const to = recordText(record, 'to')
    if (!from || !to) return []
    const label = recordText(record, 'label')
    return [{ from, to, ...(label ? { label } : {}) }]
  })
  const layout = layoutDiagram(inputs, edgeInputs)
  const markerId = `${node.id}-diagram-arrow`

  return (
    <Block
      node={node}
      title={title}
      action={
        <ZoomTriggerButton
          ariaLabel="放大查看结构图"
          testId="openui-diagram-zoom"
          onClick={() => setZoomOpen(true)}
        />
      }
    >
      <DiagramSvg title={title} markerId={markerId} layout={layout} />
      <p className="mt-1 text-xs text-[var(--secondary)]">
        {inputs.length} 个节点 · {edgeInputs.length} 条边；图形由结构化数据绘制。
      </p>
      <ZoomLightbox
        open={zoomOpen}
        onOpenChange={setZoomOpen}
        title={title}
        testId="openui-diagram-lightbox"
      >
        <DiagramSvg title={title} markerId={`${markerId}-expanded`} layout={layout} expanded />
      </ZoomLightbox>
    </Block>
  )
}

function CodeTraceBlock({
  node,
  state,
  documentNodes,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  documentNodes: OpenUIDocumentNode[]
}) {
  const title = textProp(node, 'title') ?? '代码轨迹'
  const language = textProp(node, 'language')
  const code = textProp(node, 'code') ?? ''
  const steps = recordsProp(node, 'steps').flatMap((record) => {
    const line = recordNumber(record, 'line')
    const note = recordText(record, 'note')
    if (line === null || !note) return []
    return [{ line, note }]
  })
  const bound = boundSliderReading(node, state, documentNodes)
  const activeIndex = bound ? activeTraceStep(bound.value, steps.length) : null
  const activeLine = activeIndex !== null ? steps[activeIndex]?.line ?? null : null
  const lines = code.split(/\r?\n/)

  return (
    <Block node={node} title={title}>
      <div className="overflow-auto rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2">
        <pre className="font-mono text-xs leading-6 text-[var(--ink)]" data-testid="openui-codetrace-code">
          {lines.map((line, index) => {
            const lineNumber = index + 1
            const active = activeLine === lineNumber
            return (
              <div
                key={lineNumber}
                data-testid={active ? `openui-codetrace-active-${node.id}` : undefined}
                data-line={lineNumber}
                className={active ? 'rounded bg-[var(--warning-bg)]' : undefined}
              >
                <span className="mr-2 inline-block w-6 select-none text-right text-[var(--secondary)]">
                  {lineNumber}
                </span>
                <span>{line.length > 0 ? line : ' '}</span>
              </div>
            )
          })}
        </pre>
      </div>
      <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm leading-7 text-[var(--ink)]">
        {steps.map((step, index) => (
          <li
            key={`${step.line}-${index}`}
            className={index === activeIndex ? 'font-medium' : undefined}
            data-testid={`openui-codetrace-step-${index}`}
          >
            第 {step.line} 行：{step.note}
          </li>
        ))}
      </ol>
      <p className="mt-1 text-xs text-[var(--secondary)]">
        {language ? `${language} · ` : ''}
        {bound
          ? `联动「${bound.label ?? '参数'}」= ${formatNumber(bound.value)} → 第 ${(activeIndex ?? 0) + 1} 步（范围 ${formatNumber(bound.min)}–${formatNumber(bound.max)}）`
          : '未联动参数滑杆：按上面顺序阅读每一步。'}
      </p>
    </Block>
  )
}

function PlotSvg({
  nodeId,
  title,
  xMin,
  xMax,
  yMin,
  yMax,
  xLabel,
  yLabel,
  geometry,
  expanded = false,
}: {
  nodeId: string
  title: string
  xMin: number
  xMax: number
  yMin: number
  yMax: number
  xLabel: string | null
  yLabel: string | null
  geometry: ReturnType<typeof plotGeometry>
  expanded?: boolean
}) {
  const axisY = geometry.axes[1].y1
  return (
    <svg
      role="img"
      aria-label={title}
      viewBox={`0 0 ${geometry.width} ${geometry.height}`}
      className={expanded ? 'mx-auto block h-auto w-full max-w-4xl' : 'mx-auto block h-auto w-full max-w-[26rem]'}
      data-testid={expanded ? 'openui-plot-expanded' : 'openui-plot'}
    >
      {geometry.axes.map((axis, index) => (
        <line
          key={index}
          x1={axis.x1}
          y1={axis.y1}
          x2={axis.x2}
          y2={axis.y2}
          stroke="var(--secondary)"
          strokeWidth={1}
        />
      ))}
      {geometry.path ? (
        <path d={geometry.path} fill="none" stroke="var(--primary)" strokeWidth={1.6} strokeLinejoin="round" />
      ) : null}
      {geometry.marks.map((mark, index) => (
        <circle key={index} cx={mark.x} cy={mark.y} r={2} fill="var(--primary)" />
      ))}
      {geometry.markerX !== null ? (
        <line
          data-testid={expanded ? undefined : `openui-plot-marker-${nodeId}`}
          x1={geometry.markerX}
          y1={geometry.axes[0].y1}
          x2={geometry.markerX}
          y2={axisY}
          stroke="var(--secondary)"
          strokeWidth={1}
          strokeDasharray="4 4"
        />
      ) : null}
      <text x={geometry.axes[0].x1} y={axisY + 14} fontSize={9} fill="var(--secondary)" textAnchor="middle">
        {formatNumber(xMin)}
      </text>
      <text x={geometry.width - 14} y={axisY + 14} fontSize={9} fill="var(--secondary)" textAnchor="middle">
        {formatNumber(xMax)}
      </text>
      <text x={geometry.axes[0].x1 - 6} y={geometry.axes[0].y1 + 4} fontSize={9} fill="var(--secondary)" textAnchor="end">
        {formatNumber(yMax)}
      </text>
      <text x={geometry.axes[0].x1 - 6} y={axisY + 4} fontSize={9} fill="var(--secondary)" textAnchor="end">
        {formatNumber(yMin)}
      </text>
      {xLabel ? (
        <text x={geometry.width / 2} y={geometry.height - 4} fontSize={9} fill="var(--secondary)" textAnchor="middle">
          <title>{xLabel}</title>
          {clipLabel(xLabel, expanded ? 48 : 24)}
        </text>
      ) : null}
      {yLabel ? (
        <text x={10} y={geometry.height / 2} fontSize={9} fill="var(--secondary)" textAnchor="middle">
          <title>{yLabel}</title>
          {clipLabel(yLabel, expanded ? 32 : 16)}
        </text>
      ) : null}
    </svg>
  )
}

function PlotBlock({
  node,
  state,
  documentNodes,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  documentNodes: OpenUIDocumentNode[]
}) {
  const [zoomOpen, setZoomOpen] = useState(false)
  const title = textProp(node, 'title') ?? '曲线'
  const xLabel = textProp(node, 'xLabel')
  const yLabel = textProp(node, 'yLabel')
  const seriesLabel = textProp(node, 'seriesLabel')
  const xMin = numberProp(node, 'xMin') ?? 0
  const xMax = numberProp(node, 'xMax') ?? 1
  const yMin = numberProp(node, 'yMin') ?? 0
  const yMax = numberProp(node, 'yMax') ?? 1
  const points = recordsProp(node, 'points').flatMap((record) => {
    const x = recordNumber(record, 'x')
    const y = recordNumber(record, 'y')
    return x === null || y === null ? [] : [{ x, y }]
  })
  const bound = boundSliderReading(node, state, documentNodes)
  const geometry = plotGeometry({ xMin, xMax, yMin, yMax, points, markerValue: bound?.value ?? null })

  return (
    <Block
      node={node}
      title={title}
      action={
        <ZoomTriggerButton
          ariaLabel="放大查看曲线图"
          testId="openui-plot-zoom"
          onClick={() => setZoomOpen(true)}
        />
      }
    >
      <PlotSvg
        nodeId={node.id}
        title={title}
        xMin={xMin}
        xMax={xMax}
        yMin={yMin}
        yMax={yMax}
        xLabel={xLabel}
        yLabel={yLabel}
        geometry={geometry}
      />
      <p className="mt-1 text-xs text-[var(--secondary)]">
        {seriesLabel ? `${seriesLabel} · ` : ''}
        {points.length} 个数据点（x {formatNumber(xMin)}–{formatNumber(xMax)}，y {formatNumber(yMin)}–{formatNumber(yMax)}）
        {bound
          ? `；联动「${bound.label ?? '参数'}」= ${formatNumber(bound.value)}`
          : ''}
      </p>
      <ZoomLightbox
        open={zoomOpen}
        onOpenChange={setZoomOpen}
        title={title}
        testId="openui-plot-lightbox"
      >
        <PlotSvg
          nodeId={node.id}
          title={title}
          xMin={xMin}
          xMax={xMax}
          yMin={yMin}
          yMax={yMax}
          xLabel={xLabel}
          yLabel={yLabel}
          geometry={geometry}
          expanded
        />
      </ZoomLightbox>
    </Block>
  )
}

// ---------------------------------------------------------------------------
// local interaction
// ---------------------------------------------------------------------------

function SliderBlock({
  node,
  state,
  handlers,
  readOnly,
  disabled,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  handlers: OpenUIBlockHandlers
  readOnly?: boolean
  disabled?: boolean
}) {
  const locked = Boolean(readOnly || disabled)
  const label = textProp(node, 'label') ?? '参数'
  const min = numberProp(node, 'min') ?? 0
  const max = numberProp(node, 'max') ?? 100
  const step = numberProp(node, 'step') ?? 1
  const unit = textProp(node, 'unit')
  const examples = examplesProp(node, 'examples')
  // 滑块位置与条件判定读同一个读数：实现只有 state.ts 的 `sliderReading` 一处。
  const value = sliderReading(node, state)?.value ?? min
  const inputId = `${node.id}-slider`

  return (
    <Block node={node} title={label}>
      <div className="flex items-center gap-3">
        <input
          id={inputId}
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          aria-label={label}
          disabled={locked}
          onChange={(event) => {
            if (!locked) handlers.local({ type: 'set-slider', componentId: node.id, value: Number(event.currentTarget.value) })
          }}
          className="min-w-0 flex-1"
        />
        <output htmlFor={inputId} className="shrink-0 font-mono text-sm text-[var(--ink)]">
          {value}
          {unit ?? ''}
        </output>
      </div>
      {examples.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {examples.map((example, index) => (
            <button
              key={`${example.label}-${index}`}
              type="button"
              aria-pressed={state.selectedExamples[node.id] === index}
              disabled={locked}
              onClick={() => {
                if (!locked) handlers.local({ type: 'select-example', componentId: node.id, index })
              }}
              className="rounded-lg border border-[var(--border)] px-2 py-1 text-xs text-[var(--secondary)]"
            >
              {example.label}
            </button>
          ))}
        </div>
      ) : null}
      <p className="mt-2 text-xs text-[var(--secondary)]">拖动与切换示例只改本地显示。</p>
    </Block>
  )
}

function HintBlock({
  node,
  state,
  handlers,
  readOnly,
  disabled,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  handlers: OpenUIBlockHandlers
  readOnly?: boolean
  disabled?: boolean
}) {
  const locked = Boolean(readOnly || disabled)
  const summary = textProp(node, 'summary') ?? '提示'
  const body = textProp(node, 'body') ?? ''
  const open = state.hintsOpen[node.id] === true
  const bodyId = `${node.id}-hint`

  return (
    <Block node={node}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        disabled={locked}
        onClick={() => {
          if (!locked) handlers.local({ type: 'toggle-hint', componentId: node.id })
        }}
        className="w-full text-left text-sm font-medium text-[var(--primary)]"
      >
        {summary}
      </button>
      {open ? (
        <div id={bodyId} className="mt-2 whitespace-pre-wrap break-words text-sm leading-7 text-[var(--secondary)]">
          {body}
        </div>
      ) : null}
    </Block>
  )
}

// ---------------------------------------------------------------------------
// submit
// ---------------------------------------------------------------------------

function SubmittedNote({ submitted }: { submitted: boolean }) {
  if (!submitted) return null
  return (
    <p role="status" className="mt-2 text-xs text-[var(--secondary)]" data-testid="openui-submitted">
      已提交。同一内容只记录一次，重复点击不会再产生记录。
    </p>
  )
}

function ShortAnswerBlock({
  node,
  state,
  handlers,
  readOnly,
  disabled,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  handlers: OpenUIBlockHandlers
  readOnly?: boolean
  disabled?: boolean
}) {
  const locked = Boolean(readOnly || disabled)
  const prompt = textProp(node, 'prompt') ?? '你的回答'
  const placeholder = textProp(node, 'placeholder') ?? undefined
  const hint = textProp(node, 'hint')
  const submitLabel = textProp(node, 'submitLabel') ?? '提交回答'
  const maxLength = numberProp(node, 'maxLength') ?? 1000
  const draft = state.drafts[node.id] ?? ''
  const submitted = Boolean(state.submissions[node.id])
  const inputId = `${node.id}-answer`

  return (
    <Block node={node} title={prompt}>
      <textarea
        id={inputId}
        value={draft}
        placeholder={placeholder}
        maxLength={maxLength}
        disabled={submitted || locked}
        aria-label={prompt}
        onChange={(event) => {
          if (!locked) handlers.local({ type: 'set-draft', componentId: node.id, text: event.currentTarget.value })
        }}
        className="min-h-24 w-full resize-y rounded-xl border border-[var(--border)] p-2 text-sm leading-7 disabled:bg-[var(--surface-soft)]"
      />
      {hint ? <p className="mt-1 text-xs text-[var(--secondary)]">{hint}</p> : null}
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          disabled={submitted || locked || draft.trim().length === 0}
          onClick={() => {
            if (!locked) handlers.submit(node.id, { kind: 'short-answer', text: draft })
          }}
          className="rounded-xl bg-[var(--primary)] px-3 py-1.5 text-sm font-medium text-[var(--on-primary)] disabled:opacity-50"
        >
          {submitLabel}
        </button>
        <span className="text-xs text-[var(--secondary)]">
          点击提交才会记录作答；展示与提示不算掌握证据。
        </span>
      </div>
      <SubmittedNote submitted={submitted} />
    </Block>
  )
}

function ChoiceBlock({
  node,
  state,
  practice,
  handlers,
  readOnly,
  disabled,
}: {
  node: OpenUINormalizedNode
  state: OpenUIInteractiveState
  practice: OpenUIPracticeChoice | null
  handlers: OpenUIBlockHandlers
  readOnly?: boolean
  disabled?: boolean
}) {
  const locked = Boolean(readOnly || disabled)
  const prompt = textProp(node, 'prompt') ?? '选择作答'
  const hint = textProp(node, 'hint')
  const submitLabel = textProp(node, 'submitLabel') ?? '提交选择'
  // 有绑定时选项来自题目（后端验证过的绑定），文档里的同名属性不参与。
  const options = practice ? practice.options.map((option) => option.text) : listProp(node, 'options')
  const multiple = practice?.multiple ?? false
  const selected = state.selections[node.id] ?? []
  const submitted = Boolean(state.submissions[node.id])
  const groupName = `${node.id}-choice`
  const helpId = `${node.id}-choice-help`

  return (
    <Block node={node} title={prompt}>
      <fieldset className="space-y-1" disabled={submitted || locked}>
        <legend className="sr-only">{prompt}</legend>
        {options.map((option, index) => (
          <label key={index} className="flex items-start gap-2 text-sm text-[var(--ink)]">
            <input
              type={multiple ? 'checkbox' : 'radio'}
              name={multiple ? undefined : groupName}
              className="mt-0.5"
              checked={selected.includes(index)}
              aria-describedby={helpId}
              onChange={() => {
                if (!locked) handlers.local({ type: 'select-option', componentId: node.id, optionIndex: index })
              }}
            />
            <span className="break-words">{option}</span>
          </label>
        ))}
      </fieldset>
      <p id={helpId} className="mt-1 text-xs text-[var(--secondary)]">
        {multiple ? '多选题：可以选中多项，提交前可随时取消。' : '单选题：只能选中一项。'}
        {hint ? ` ${hint}` : ''}
      </p>
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          disabled={submitted || locked || selected.length === 0}
          onClick={() => {
            if (locked || selected.length === 0) return
            handlers.submit(node.id, { kind: 'choice', optionIndices: [...selected] })
          }}
          className="rounded-xl bg-[var(--primary)] px-3 py-1.5 text-sm font-medium text-[var(--on-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--primary)] disabled:opacity-50"
        >
          {submitLabel}
        </button>
        <span className="text-xs text-[var(--secondary)]">
          只有“提交”会记录作答；仅选择选项不算。
        </span>
      </div>
      <SubmittedNote submitted={submitted} />
    </Block>
  )
}
