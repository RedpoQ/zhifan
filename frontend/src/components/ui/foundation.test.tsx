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
  it('composes card regions and forwards props, refs and class overrides', () => {
    const ref = createRef<HTMLDivElement>()
    render(<Card ref={ref} className="rounded-xl" aria-label="资料">
      <CardHeader><CardTitle>学习单元</CardTitle><CardDescription>规则摘要</CardDescription></CardHeader>
      <CardContent>完整正文入口</CardContent><CardFooter>直接回忆</CardFooter>
    </Card>)
    expect(ref.current).toBe(screen.getByLabelText('资料'))
    expect(ref.current).toHaveClass('rounded-xl', 'bg-card')
    expect(ref.current).not.toHaveClass('rounded-lg')
    for (const text of ['学习单元', '规则摘要', '完整正文入口', '直接回忆']) {
      expect(screen.getByText(text)).toBeInTheDocument()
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
      <label htmlFor="title">资料名称</label><Input id="title" ref={inputRef} onChange={change} />
      <label htmlFor="answer">你的回答</label><Textarea id="answer" ref={textareaRef} defaultValue={raw} />
      <Input aria-label="不可编辑" disabled />
      <Textarea aria-label="保存中" disabled />
    </>)
    fireEvent.change(screen.getByRole('textbox', { name: '资料名称' }), { target: { value: '技术资料' } })
    expect(change).toHaveBeenCalledOnce()
    expect(inputRef.current).toBe(screen.getByRole('textbox', { name: '资料名称' }))
    expect(textareaRef.current?.value).toBe(raw)
    expect(screen.getByRole('textbox', { name: '不可编辑' })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: '保存中' })).toBeDisabled()
    expect(textareaRef.current).toHaveClass('focus-visible:ring-ring', 'border-input')
  })

  it('provides neutral and destructive badge variants without assigning business truth', () => {
    render(<><Badge variant="outline">状态未知</Badge><Badge variant="secondary">解析中</Badge>
      <Badge variant="destructive">解析失败</Badge><Badge>已保存</Badge></>)
    expect(screen.getByText('状态未知')).toHaveClass('text-foreground')
    expect(screen.getByText('解析中')).toHaveClass('text-secondary-foreground')
    expect(screen.getByText('解析失败')).toHaveClass('bg-destructive', 'text-destructive-foreground')
    expect(screen.getByText('已保存')).toHaveClass('bg-primary')
  })

  it('supports accessible alerts and forwards refs to actual heading/div elements', () => {
    const titleRef = createRef<HTMLHeadingElement>()
    const descriptionRef = createRef<HTMLDivElement>()
    render(<Alert variant="destructive"><AlertTitle ref={titleRef}>读取失败</AlertTitle>
      <AlertDescription ref={descriptionRef}>请重试，尚未确认保存。</AlertDescription></Alert>)
    expect(screen.getByRole('alert')).toHaveClass('text-destructive')
    expect(titleRef.current).toBe(screen.getByRole('heading', { name: '读取失败' }))
    expect(descriptionRef.current?.tagName).toBe('DIV')
    expect(descriptionRef.current).toHaveTextContent('尚未确认保存')
  })

  it('distinguishes decorative separators from semantic orientation', () => {
    render(<><Separator data-testid="decoration" /><Separator decorative={false} orientation="vertical" /></>)
    expect(screen.getByTestId('decoration')).toHaveAttribute('role', 'none')
    expect(screen.getByRole('separator')).toHaveAttribute('aria-orientation', 'vertical')
    expect(screen.getByRole('separator')).toHaveClass('w-[1px]', 'bg-border')
  })

  it('allows explicit loading semantics without fabricating completion and respects reduced motion', () => {
    render(<Skeleton role="status" aria-label="正在读取正文" className="h-20" />)
    expect(screen.getByRole('status')).toHaveAttribute('aria-label', '正在读取正文')
    expect(screen.getByRole('status')).toHaveClass('motion-safe:animate-pulse', 'bg-surface-container-low', 'h-20')
    expect(screen.getByRole('status')).not.toHaveAttribute('aria-valuenow')
  })
})
