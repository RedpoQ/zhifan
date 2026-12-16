/**
 * 数学公式的只读呈现：所有节点都经 React 文本与语义元素输出，不注入 HTML、
 * 不加载外部字体或脚本。表达式在本地解析失败时由调用方回退到原始文本，
 * 所以本组件只接收已经确认可解析的 `MathNode`。
 */

import { Fragment, type ReactNode } from 'react'

import type { MathNode } from './math-formula'

const SPACE_TEXT: Record<Extract<MathNode, { kind: 'space' }>['width'], string> = {
  thin: '\u2009',
  normal: '\u2005',
  quad: '\u2003',
}

function renderMathNode(node: MathNode, key: string): ReactNode {
  switch (node.kind) {
    case 'row':
      return (
        <Fragment key={key}>
          {node.children.map((child, index) => renderMathNode(child, `${key}-${index}`))}
        </Fragment>
      )
    case 'identifier':
      return (
        <span key={key} className="italic">
          {node.text}
        </span>
      )
    case 'number':
      return <Fragment key={key}>{node.text}</Fragment>
    case 'upright':
      return <Fragment key={key}>{node.text}</Fragment>
    case 'symbol':
      return (
        <span key={key} className="mx-0.5">
          {node.text}
        </span>
      )
    case 'space':
      return <Fragment key={key}>{SPACE_TEXT[node.width]}</Fragment>
    case 'line-break':
      return <br key={key} />
    case 'bold':
      return (
        <strong key={key} className="font-semibold">
          {renderMathNode(node.body, `${key}-bold`)}
        </strong>
      )
    case 'frac':
      return (
        <span
          key={key}
          data-testid="math-fraction"
          className="mx-0.5 inline-flex flex-col items-stretch align-middle text-[0.92em] leading-tight"
        >
          <span className="block px-1 text-center">
            {renderMathNode(node.numerator, `${key}-num`)}
          </span>
          <span className="block border-t border-current px-1 text-center">
            {renderMathNode(node.denominator, `${key}-den`)}
          </span>
        </span>
      )
    case 'sqrt':
      return (
        <span key={key} className="inline-flex items-baseline align-middle">
          {node.index ? (
            <span className="mr-px text-[0.65em] leading-none">
              {renderMathNode(node.index, `${key}-index`)}
            </span>
          ) : null}
          <span aria-hidden="true" className="leading-none">
            √
          </span>
          <span className="border-t border-current px-0.5">
            {renderMathNode(node.radicand, `${key}-radicand`)}
          </span>
        </span>
      )
    case 'script':
      return (
        <span key={key}>
          {renderMathNode(node.base, `${key}-base`)}
          {node.sup ? (
            <sup className="ml-px text-[0.72em] leading-none">
              {renderMathNode(node.sup, `${key}-sup`)}
            </sup>
          ) : null}
          {node.sub ? (
            <sub className="ml-px text-[0.72em] leading-none">
              {renderMathNode(node.sub, `${key}-sub`)}
            </sub>
          ) : null}
        </span>
      )
    case 'delimited':
      return (
        <span key={key}>
          {node.open ? <span>{node.open}</span> : null}
          <span className="px-px">{renderMathNode(node.body, `${key}-body`)}</span>
          {node.close ? <span>{node.close}</span> : null}
        </span>
      )
    default: {
      const exhaustive: never = node
      return exhaustive
    }
  }
}

export interface MathFormulaProps {
  node: MathNode
  source: string
  display: boolean
}

export function MathFormula({ node, source, display }: MathFormulaProps) {
  if (display) {
    return (
      <div
        role="math"
        data-testid="math-block"
        data-math-source={source}
        title={source}
        className="my-2 min-w-0 max-w-full overflow-x-auto py-1 text-center text-[1.05em] leading-loose text-[var(--ink)]"
      >
        <span className="inline-block whitespace-nowrap">
          {renderMathNode(node, 'block')}
        </span>
      </div>
    )
  }
  return (
    <span
      role="math"
      data-testid="math-inline"
      data-math-source={source}
      title={source}
      className="mx-0.5 inline align-middle"
    >
      {renderMathNode(node, 'inline')}
    </span>
  )
}
