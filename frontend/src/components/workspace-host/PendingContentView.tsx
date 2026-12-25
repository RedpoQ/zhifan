/**
 * 尚未接入的内容类型占位（`document` / `lesson` / `practice`）。
 *
 * 注册表按 `ContentKind` 分发；这些类型的视图还没有 owner（资料视图归 W4/W0
 * 决定、无资料教学 artifact 归 W2、练习归 W6）。显式给出占位而不是空白，
 * 让接线缺口在界面上可见，也避免“未注册”和“加载失败”混为一谈。
 */

import { MissingResourceView } from './MissingResourceView'
import type { TabRendererProps } from './registry'
import { contentKindLabel } from '@/lib/workspace/content-ref'

export function PendingContentView({ content }: TabRendererProps) {
  return (
    <MissingResourceView
      reason="renderer-unregistered"
      detail={`${contentKindLabel(content.kind)} 视图尚未接入`}
    />
  )
}
