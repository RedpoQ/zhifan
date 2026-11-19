import { useSearchParams } from 'react-router-dom'

import { resolveSettingsSection, type SettingsSectionId } from '@/lib/routes'

/**
 * 当前设置分类（唯一读数点）。
 *
 * `?tab=` 是主入口，`#hash` 是旧深链兜底，两者共用一个判定
 * （`lib/routes.ts::resolveSettingsSection`）。分类导航的高亮与分区的可见性都读
 * 这里，所以不会出现"导航说在 A、内容显示 B"。
 */
export function useActiveSettingsSection(): SettingsSectionId {
  const [searchParams] = useSearchParams()
  return resolveSettingsSection(searchParams, window.location.hash)
}
