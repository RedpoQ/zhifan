/**
 * 本地 KaTeX 渲染入口：只做无脚本、无网络、无信任扩展的排版。
 *
 * `trust: false` 关闭 \href / \url / \htmlClass 等会引入任意属性或导航命令；
 * `output: 'html'` 只产出可见排版节点，文字替代由调用方保留的语义节点提供。
 * 解析失败返回 null，由正文渲染回退到原始公式文本。
 */

import katex from 'katex'
import 'katex/dist/katex.min.css'

export interface KaTeXRenderOptions {
  displayMode: boolean
}

export function renderKaTeXHtml(
  source: string,
  { displayMode }: KaTeXRenderOptions,
): string | null {
  try {
    return katex.renderToString(source, {
      displayMode,
      throwOnError: true,
      strict: 'ignore',
      trust: false,
      output: 'html',
    })
  } catch {
    return null
  }
}
