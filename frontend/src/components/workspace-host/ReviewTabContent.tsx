/**
 * 复习会话的宿主渲染入口。
 *
 * W6 的 `ReviewTabRenderer` 自己 `useMemo` 创建 adapter 并 load/release，与宿主
 * （`PaneView` 创建 adapter、调用 `load`、发布到 `AdapterIndex`、卸载时
 * `serializeState` 后 `release`）会形成两个 adapter：渲染用的那个不参与
 * 上下文与恢复，宿主那个拿不到草稿。
 *
 * 这里把 **宿主创建的 adapter** 直接交给 `ReviewView`，让复习和其它内容类型
 * 走同一条生命周期。W6 若要合并 `ReviewTabRenderer`，只需改用这个形状。
 */

import { ReviewView } from '@/components/review/ReviewView'
import { ReviewSessionAdapter } from '@/components/review/review-session-adapter'

import { MissingResourceView } from './MissingResourceView'
import type { TabRendererProps } from './registry'

export function ReviewTabContent({ adapter }: TabRendererProps) {
  if (!(adapter instanceof ReviewSessionAdapter)) {
    return <MissingResourceView reason="renderer-unregistered" detail="复习视图缺少适配器" />
  }
  return <ReviewView adapter={adapter} />
}
