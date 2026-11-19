import { createRef } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Alert, AlertDescription, AlertTitle } from './alert'
import { Badge } from './badge'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from './card'
import { Input } from './input'
import { Separator } from './separator'
import { Skeleton } from './skeleton'
import { Textarea } from './textarea'

describe('shared shadcn foundation', () => {
/**
 * 这些字符串全部是**测试自己的 fixture**（组件的无障碍名、示例内容），
 * 组件不知道它们的措辞。
 */
const LABELS = {
  card: '资料',
  titleInput: '资料名称',
  answerInput: '你的回答',
  readOnly: '不可编辑',
  saving: '保存中',
} as const
const FIXTURE = {
  title: '学习单元',
  description: '规则摘要',
  content: '完整正文入口',
  footer: '直接回忆',
} as const
/** Alert 的标题与说明（错误提示原文，组件只负责排版）。 */
const ALERT = { title: '读取失败', description: '请重试，尚未确认保存。' } as const
/** Skeleton 的无障碍名（由调用方提供）。 */
const SKELETON_LABEL = '正在读取正文'
  it('composes card regions and forwards props, refs and class overrides', () => {
    const ref = createRef<HTMLDivElement>()
    render(<Card ref={ref} className="rounded-xl" aria-label={LABELS.card}>
      <CardHeader><CardTitle>{FIXTURE.title}</CardTitle><CardDescription>{FIXTURE.description}</CardDescription></CardHeader>
      <CardContent>{FIXTURE.content}</CardContent><CardFooter>{FIXTURE.footer}</CardFooter>
    </Card>)
    expect(ref.current).toBe(screen.getByLabelText(LABELS.card))
    expect(ref.current).toHaveClass('rounded-xl', 'bg-card')
    expect(ref.current).not.toHaveClass('rounded-lg')
    const card = screen.getByLabelText(LABELS.card)
    for (const text of Object.values(FIXTURE)) {
      expect(card).toHaveTextContent(text)
    }
  })

  it('renders the primary and secondary content surfaces as two distinct levels', () => {
    render(<>
      <Card aria-label="主层级分区" />
      <Card aria-label="次层级块" surface="block" />
    </>)
    const section = screen.getByLabelText('主层级分区')
    const block = screen.getByLabelText('次层级块')

    expect(section).toHaveClass('rounded-panel', 'bg-card', 'shadow-card')
    expect(section).not.toHaveClass('rounded-card')
    expect(block).toHaveClass('rounded-card', 'bg-[var(--surface-soft)]')
    expect(block).not.toHaveClass('rounded-panel')
    expect(block).not.toHaveClass('shadow-card')
  })

  it('keeps native input/textarea labels, raw whitespace, events and disabled state', () => {
    const inputRef = createRef<HTMLInputElement>()
    const textareaRef = createRef<HTMLTextAreaElement>()
    const change = vi.fn()
    const raw = '  原始回答\n\t保留缩进  '
    render(<>
      <label htmlFor="title">{LABELS.titleInput}</label><Input id="title" ref={inputRef} onChange={change} />
      <label htmlFor="answer">{LABELS.answerInput}</label><Textarea id="answer" ref={textareaRef} defaultValue={raw} />
      <Input aria-label={LABELS.readOnly} disabled />
      <Textarea aria-label={LABELS.saving} disabled />
    </>)
    fireEvent.change(screen.getByRole('textbox', { name: LABELS.titleInput }), { target: { value: 'faq.md' } })
    expect(change).toHaveBeenCalledOnce()
    expect(inputRef.current).toBe(screen.getByRole('textbox', { name: LABELS.titleInput }))
    expect(textareaRef.current?.value).toBe(raw)
    expect(screen.getByRole('textbox', { name: LABELS.readOnly })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: LABELS.saving })).toBeDisabled()
    expect(textareaRef.current).toHaveClass('focus-visible:ring-ring', 'border-input')
  })

  it('provides neutral and destructive badge variants without assigning business truth', () => {
    // 变体靠结构区分，不靠徽标里写的是哪个词：每个徽标在测试里自带定位 id。
    render(<><Badge variant="outline" data-testid="badge-unknown">状态未知</Badge><Badge variant="secondary" data-testid="badge-parsing">解析中</Badge>
      <Badge variant="destructive" data-testid="badge-failed">解析失败</Badge><Badge data-testid="badge-saved">已保存</Badge></>)
    expect(screen.getByTestId('badge-unknown')).toHaveClass('text-foreground')
    expect(screen.getByTestId('badge-parsing')).toHaveClass('text-secondary-foreground')
    expect(screen.getByTestId('badge-failed')).toHaveClass('bg-destructive', 'text-destructive-foreground')
    expect(screen.getByTestId('badge-saved')).toHaveClass('bg-primary')
  })

  it('supports accessible alerts and forwards refs to actual heading/div elements', () => {
    const titleRef = createRef<HTMLHeadingElement>()
    const descriptionRef = createRef<HTMLDivElement>()
    render(<Alert variant="destructive"><AlertTitle ref={titleRef}>{ALERT.title}</AlertTitle>
      <AlertDescription ref={descriptionRef}>{ALERT.description}</AlertDescription></Alert>)
    expect(screen.getByRole('alert')).toHaveClass('text-destructive')
    expect(titleRef.current).toBe(screen.getByRole('heading', { name: ALERT.title }))
    expect(descriptionRef.current?.tagName).toBe('DIV')
    expect(descriptionRef.current).toHaveTextContent(ALERT.description)
  })

  it('distinguishes decorative separators from semantic orientation', () => {
    render(<><Separator data-testid="decoration" /><Separator decorative={false} orientation="vertical" /></>)
    expect(screen.getByTestId('decoration')).toHaveAttribute('role', 'none')
    expect(screen.getByRole('separator')).toHaveAttribute('aria-orientation', 'vertical')
    expect(screen.getByRole('separator')).toHaveClass('w-[1px]', 'bg-border')
  })

  it('allows explicit loading semantics without fabricating completion and respects reduced motion', () => {
    render(<Skeleton role="status" aria-label={SKELETON_LABEL} className="h-20" />)
    expect(screen.getByRole('status')).toHaveAttribute('aria-label', SKELETON_LABEL)
    expect(screen.getByRole('status')).toHaveClass('motion-safe:animate-pulse', 'bg-surface-container-low', 'h-20')
    expect(screen.getByRole('status')).not.toHaveAttribute('aria-valuenow')
  })
})
